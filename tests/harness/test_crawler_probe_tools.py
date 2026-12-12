# =============================================================================
# File Name   : tests/harness/test_crawler_probe_tools.py
# Purpose     : crawler_probe MCP 도구 — 잘못된 입력 거부·dry-run·실행 경로 검증
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성
# =============================================================================
# 네트워크·브라우저 없이 실행된다 (DNS 와 subprocess 는 가짜로 대체).
from __future__ import annotations

import json
import socket
import subprocess
from types import SimpleNamespace

import pytest

from harness.mcp.tools import crawler_probe_tools as t


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    """기본은 관리자 토큰으로 가정 (권한 테스트에서만 덮어씀). 감사 로그는 실제 파일에 쓰지 않는다."""
    monkeypatch.setattr(t.scope_guard, "_current_scopes", lambda: {"mcp:tools", "mcp:admin"})
    monkeypatch.setattr(t.scope_guard, "_record_audit", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def fake_dns(monkeypatch):
    """DNS 조회를 가짜로: internal.example 은 사설 IP, 나머지는 공인 IP"""
    def fake_getaddrinfo(host, *_a, **_k):
        if host == "nohost.example":
            raise socket.gaierror("not found")
        ip = "10.0.0.5" if host == "internal.example" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0))]
    monkeypatch.setattr(t.socket, "getaddrinfo", fake_getaddrinfo)


# ---------------------------------------------------------------- 잘못된 입력
@pytest.mark.parametrize("bad", [
    None, "", "   ", 123,
    "ftp://example.com/", "file:///etc/passwd", "javascript:alert(1)",
    "http://localhost:8003/", "http://127.0.0.1/", "http://[::1]/", "http://10.1.2.3/",
    "http://192.168.0.1/", "http://169.254.169.254/latest/meta-data/",  # 클라우드 메타데이터
    "http://user:pw@example.com/", "https://internal.example/", "https://nohost.example/",
    "https://example.com/a b", "https://example.com/" + "a" * 2100, "http://svc.internal/",
])
def test_rejects_bad_urls(bad):
    res = t.crawler_probe(bad)
    assert res["ok"] is False and "error" in res


@pytest.mark.parametrize("kw", [
    {"wait_ms": -1}, {"wait_ms": 20000}, {"wait_ms": "3000"}, {"wait_ms": True},
    {"timeout_seconds": 5}, {"timeout_seconds": 151}, {"timeout_seconds": 9999},
])
def test_rejects_bad_numbers(kw):
    res = t.crawler_probe("https://example.com/", **kw)
    assert res["ok"] is False and "error" in res


# ---------------------------------------------------------------- dry-run
def test_dry_run_default_does_not_execute(monkeypatch):
    called = []
    monkeypatch.setattr(t.subprocess, "run", lambda *a, **k: called.append(1))
    res = t.crawler_probe("https://www.samsungfire.com/")
    assert res["dry_run"] is True and res["executed"] is False and not called
    assert res["command"][1:3] == ["src/probe.ts", "https://www.samsungfire.com/"]
    assert set(res["readiness"]) >= {"tsx_installed", "hero_installed", "probe_script_exists"}


def test_execute_requires_confirmation(monkeypatch):
    called = []
    monkeypatch.setattr(t.subprocess, "run", lambda *a, **k: called.append(1))
    res = t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=False)
    assert res["executed"] is False and not called


# ---------------------------------------------------------------- 실행 경로
def _ready(monkeypatch, tmp_path):
    monkeypatch.setattr(t, "_readiness", lambda: {"crawler_dir": str(tmp_path), "probe_script_exists": True,
                                                  "tsx_installed": True, "hero_installed": True})
    monkeypatch.setattr(t, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(t, "PROJECT_ROOT", tmp_path)


def test_not_installed_returns_error(monkeypatch):
    monkeypatch.setattr(t, "_readiness", lambda: {"probe_script_exists": True, "tsx_installed": False,
                                                  "hero_installed": False})
    res = t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=True)
    assert res["ok"] is False and "npm install" in res["error"]


def test_execute_saves_report(monkeypatch, tmp_path):
    _ready(monkeypatch, tmp_path)
    report = {"ok": True, "finalUrl": "https://example.com/", "listApiCandidates": []}
    monkeypatch.setattr(t.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="log line\n" + json.dumps(report) + "\n", stderr=""))
    res = t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=True)
    assert res["ok"] is True and res["report"]["finalUrl"] == "https://example.com/"
    saved = tmp_path / res["saved_path"]
    assert saved.exists() and json.loads(saved.read_text())["report"] == report


def test_execute_timeout(monkeypatch, tmp_path):
    _ready(monkeypatch, tmp_path)
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="tsx", timeout=10)
    monkeypatch.setattr(t.subprocess, "run", boom)
    res = t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=True, timeout_seconds=10)
    assert res["ok"] is False and "중단" in res["error"]


def test_execute_without_json(monkeypatch, tmp_path):
    _ready(monkeypatch, tmp_path)
    monkeypatch.setattr(t.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=1, stdout="no json here", stderr="Error: chrome failed"))
    res = t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=True)
    assert res["ok"] is False and "chrome failed" in res["stderr_tail"]


# ---------------------------------------------------------------- 관리자 전용 (A안)
@pytest.mark.parametrize("scopes", [{"mcp:tools"}, set(), None])
def test_non_admin_blocked_even_dry_run(monkeypatch, scopes):
    """일반 scope·빈 scope·scope 확인 불가(None) 모두 dry-run 포함 거부, 실행 없음"""
    monkeypatch.setattr(t.scope_guard, "_current_scopes", lambda: scopes)
    called = []
    monkeypatch.setattr(t.subprocess, "run", lambda *a, **k: called.append(1))
    with pytest.raises(PermissionError, match="mcp:admin"):
        t.crawler_probe("https://example.com/")
    with pytest.raises(PermissionError):
        t.crawler_probe("https://example.com/", dry_run=False, execute_confirmed=True)
    assert not called


def test_block_is_independent_of_guard_mode(monkeypatch):
    """전체 가드 모드가 off 여도 이 도구는 막힌다"""
    monkeypatch.setenv("SPS_MCP_ADMIN_SCOPE_MODE", "off")
    monkeypatch.setattr(t.scope_guard, "_current_scopes", lambda: {"mcp:tools"})
    with pytest.raises(PermissionError):
        t.crawler_probe("https://example.com/")


def test_block_is_audited(monkeypatch):
    """거부·허용 판정이 감사 로그 함수로 전달된다"""
    records = []
    monkeypatch.setattr(t.scope_guard, "_record_audit", lambda *a, **k: records.append((a, k)))
    t.crawler_probe("https://example.com/")  # 관리자 → 허용
    monkeypatch.setattr(t.scope_guard, "_current_scopes", lambda: None)
    with pytest.raises(PermissionError):
        t.crawler_probe("https://example.com/")
    assert [r[0][2] for r in records] == ["allowed", "blocked"]
    assert records[1][1] == {"scope_known": False}
