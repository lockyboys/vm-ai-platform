# =============================================================================
# File Name   : harness/mcp/tools/crawler_probe_tools.py
# Purpose     : Ulixee Hero 패시브 프로브를 SPS Harness MCP 도구(crawler_probe)로 제공
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261206 | Claude | 최초 작성 — 일반 공개 URL 패시브 프로브 (결과는 파일로만 저장)
# 20261206 | Claude | 관리자(mcp:admin) 전용으로 제한 — 전체 가드 모드와 무관하게 항상 적용
# =============================================================================
# 이 파일은 무엇을 하나요?
# - 사용자가 준 공개 URL 을 Ulixee Hero(Node)로 한 번 열어 "관찰만" 하고 보고서를 돌려줍니다.
#   (최종 URL·상태코드·제목·DOM 구조·페이지네이션 후보·XHR/Fetch 목록 API 후보·로그인/CAPTCHA 징후)
# - 실제 브라우저 작업은 crawler/insurer_terms/src/probe.ts 가 하고, 이 파일은 그것을 안전하게 실행합니다.
#
# 안전 규칙
# - dry_run=True(기본)는 아무것도 실행하지 않고 실행 계획과 준비 상태만 돌려줍니다.
# - 실제 실행은 execute_confirmed=True 일 때만 합니다 (사용자 승인 후).
# - http/https 공개 주소만 허용합니다. localhost·사설망·링크로컬·클라우드 메타데이터 주소는 거부합니다
#   (MCP 서버가 내부망을 대신 조회하는 SSRF 를 막기 위함).
# - URL 안의 아이디/비밀번호는 거부합니다. 클릭·입력·로그인·CAPTCHA 우회를 하지 않습니다.
# - 실행 제한 시간은 최대 150초(사용자 지침: 2분30초)입니다.
# - 결과는 파일(crawler/insurer_terms/output/probe/)로만 저장합니다. DB 에는 쓰지 않습니다.
from __future__ import annotations

import ipaddress
import json
import re
import socket
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import config  # 사용자 지침 4: 루트 공통 설정
from common.common_function import now_kst_iso, write_json_atomic  # 사용자 지침 4: 공통 기능
from harness.mcp import scope_guard  # 관리자 scope 판정은 기존 가드 모듈을 재사용 (중복 구현 없음)

# 프로젝트 루트 — config 에 값이 있으면 그것을, 없으면 이 파일 위치로 계산
PROJECT_ROOT = Path(getattr(config, "PROJECT_ROOT", Path(__file__).resolve().parents[3]))
# Hero 크롤러 폴더 — config.HERO_CRAWLER_DIR 로 바꿀 수 있음
CRAWLER_DIR = Path(getattr(config, "HERO_CRAWLER_DIR", PROJECT_ROOT / "crawler" / "insurer_terms"))
PROBE_SCRIPT = "src/probe.ts"
OUTPUT_DIR = CRAWLER_DIR / "output" / "probe"

MAX_TIMEOUT_SECONDS = 150  # 사용자 지침: 2분30초 넘게 응답 없으면 멈춤
MAX_URL_LENGTH = 2000


class ProbeInputError(ValueError):
    """잘못된 입력(URL·숫자 범위)일 때 발생"""


def _is_public_ip(ip_text: str) -> bool:
    """공인 IP 인지 판정한다. 사설·루프백·링크로컬·예약·멀티캐스트·미지정 주소는 False."""
    ip = ipaddress.ip_address(ip_text)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified)


def validate_url(url: Any, resolve_dns: bool = True) -> str:
    """
    프로브 대상 URL 을 검증하고 앞뒤 공백을 뺀 값을 돌려준다.

    거부 조건: 문자열 아님/빈 값/너무 김, http·https 아님, 호스트 없음, URL 에 계정정보 포함,
    localhost 계열 이름, 사설·내부 IP(직접 입력 또는 DNS 결과).
    """
    if not isinstance(url, str) or not url.strip():
        raise ProbeInputError("url 은 비어 있지 않은 문자열이어야 합니다")
    url = url.strip()
    if len(url) > MAX_URL_LENGTH:
        raise ProbeInputError(f"url 길이가 {MAX_URL_LENGTH}자를 넘습니다")
    if re.search(r"\s", url):
        raise ProbeInputError("url 에 공백·줄바꿈이 들어 있습니다")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ProbeInputError("http 또는 https 주소만 허용합니다")
    if parsed.username or parsed.password:
        raise ProbeInputError("URL 안의 아이디/비밀번호는 허용하지 않습니다")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ProbeInputError("url 에 호스트가 없습니다")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        raise ProbeInputError("내부 주소(localhost 등)는 프로브할 수 없습니다")
    try:  # 호스트가 IP 로 직접 들어온 경우
        if not _is_public_ip(host):
            raise ProbeInputError("사설·내부 IP 는 프로브할 수 없습니다")
        return url
    except ValueError as exc:
        if isinstance(exc, ProbeInputError):
            raise
    if resolve_dns:  # 도메인이면 DNS 결과가 모두 공인 IP 인지 확인
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as exc:
            raise ProbeInputError(f"호스트 이름을 찾을 수 없습니다: {host}") from exc
        for info in infos:
            if not _is_public_ip(info[4][0]):
                raise ProbeInputError(f"내부 IP 로 연결되는 호스트입니다: {host}")
    return url


def _bounded_int(name: str, value: Any, low: int, high: int) -> int:
    """정수 범위 검증 (bool 은 거부)"""
    if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
        raise ProbeInputError(f"{name} 은 {low}~{high} 사이 정수여야 합니다: {value!r}")
    return value


def _require_admin_scope() -> None:
    """
    crawler_probe 전용 관리자 확인 (LuckyBoys 결정 2026-12-06: "A. 이 도구만 막기").

    - 전체 가드 모드(SPS_MCP_ADMIN_SCOPE_MODE: off/audit/enforce)와 관계없이 항상 적용한다.
      (전체 모드를 enforce 로 바꾸면 다른 7개 관리자 도구까지 막히므로, 이 도구만 따로 막는다)
    - 현재 요청 토큰에 scope_guard.ADMIN_SCOPE('mcp:admin')가 있어야 통과한다.
    - 토큰 scope 를 읽을 수 없으면(None) 거부한다 — 모르면 막는다(fail-closed).
    - 판정은 기존 감사 로그(harness/memory/scope_audit/admin_scope_calls.jsonl)에 남긴다.
    """
    scopes = scope_guard._current_scopes()
    if scopes is not None and scope_guard.ADMIN_SCOPE in scopes:
        scope_guard._record_audit("crawler_probe", "tool_enforce", "allowed", scope_known=True)
        return
    scope_guard._record_audit("crawler_probe", "tool_enforce", "blocked", scope_known=scopes is not None)
    raise PermissionError(f"Tool 'crawler_probe' requires the '{scope_guard.ADMIN_SCOPE}' scope.")


def _readiness() -> dict[str, Any]:
    """실행 준비 상태: 크롤러 폴더·프로브 스크립트·node_modules(tsx, hero) 존재 여부"""
    return {
        "crawler_dir": str(CRAWLER_DIR),
        "probe_script_exists": (CRAWLER_DIR / PROBE_SCRIPT).exists(),
        "tsx_installed": (CRAWLER_DIR / "node_modules" / ".bin" / "tsx").exists(),
        "hero_installed": (CRAWLER_DIR / "node_modules" / "@ulixee" / "hero-playground").exists(),
    }


def _output_path(url: str) -> Path:
    """결과 파일 경로: output/probe/YYYYMMDD_HHMMSS_<호스트>.json (KST)"""
    stamp = datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y%m%d_%H%M%S")
    host = re.sub(r"[^A-Za-z0-9.-]", "_", urlparse(url).hostname or "unknown")
    return OUTPUT_DIR / f"{stamp}_{host}.json"


def crawler_probe(
    url: str,
    dry_run: bool = True,
    execute_confirmed: bool = False,
    wait_ms: int = 3000,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """
    공개 웹페이지를 Ulixee Hero 로 한 번 열어 구조를 관찰하는 패시브 프로브.

    - dry_run=True(기본): 실행하지 않고 검증 결과·실행 명령·준비 상태만 돌려준다.
    - 실제 실행: dry_run=False 와 execute_confirmed=True(사용자 승인 후)가 모두 필요하다.
    - 반환: ok, saved_path(결과 JSON), report(최종URL·상태코드·DOM 구조·목록 API 후보·차단 징후 등)
    - 클릭·입력·로그인·CAPTCHA 우회를 하지 않으며, 내부망 주소는 거부한다.
    - 관리자('mcp:admin' scope) 전용: 그 외 호출은 dry-run 포함 PermissionError 로 거부한다.
    """
    _require_admin_scope()  # 가장 먼저 — 관리자가 아니면 어떤 입력 검증·실행도 하지 않는다
    checked_at = now_kst_iso()
    try:
        url = validate_url(url)
        wait_ms = _bounded_int("wait_ms", wait_ms, 0, 15000)
        timeout_seconds = _bounded_int("timeout_seconds", timeout_seconds, 10, MAX_TIMEOUT_SECONDS)
    except ProbeInputError as exc:
        return {"ok": False, "error": str(exc), "checked_at": checked_at}

    # probe.ts 내부 페이지 제한시간은 전체 제한보다 짧게 (정리할 시간을 남김)
    page_timeout_ms = max(5000, (timeout_seconds - 20) * 1000)
    command = [str(CRAWLER_DIR / "node_modules" / ".bin" / "tsx"), PROBE_SCRIPT, url, str(wait_ms), str(page_timeout_ms)]
    plan = {"command": command, "cwd": str(CRAWLER_DIR), "timeout_seconds": timeout_seconds,
            "readiness": _readiness(), "checked_at": checked_at}

    if dry_run or not execute_confirmed:
        return {"ok": True, "dry_run": True, "executed": False,
                "note": "실제 실행은 dry_run=False, execute_confirmed=True(사용자 승인 후)가 필요합니다", **plan}

    ready = plan["readiness"]
    if not (ready["probe_script_exists"] and ready["tsx_installed"] and ready["hero_installed"]):
        return {"ok": False, "executed": False,
                "error": "Hero 실행 준비가 안 되었습니다 (crawler 폴더에서 npm install 필요)", **plan}

    try:
        proc = subprocess.run(command, cwd=CRAWLER_DIR, capture_output=True, text=True,
                              timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        return {"ok": False, "executed": True, "error": f"{timeout_seconds}초 안에 끝나지 않아 중단했습니다", **plan}

    # probe.ts 는 표준출력 마지막 줄에 JSON 한 개를 쓴다
    lines = [ln for ln in (proc.stdout or "").splitlines() if ln.strip().startswith("{")]
    if not lines:
        return {"ok": False, "executed": True, "returncode": proc.returncode,
                "error": "프로브 결과 JSON 을 읽지 못했습니다",
                "stderr_tail": (proc.stderr or "")[-2000:], **plan}
    try:
        report = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        return {"ok": False, "executed": True, "error": f"결과 JSON 해석 실패: {exc}", **plan}

    saved = _output_path(url)
    saved.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(saved, {"checked_at": checked_at, "url": url, "report": report})
    return {"ok": bool(report.get("ok")), "executed": True, "returncode": proc.returncode,
            "saved_path": str(saved.relative_to(PROJECT_ROOT)) if saved.is_relative_to(PROJECT_ROOT) else str(saved),
            "report": report, "checked_at": checked_at}
