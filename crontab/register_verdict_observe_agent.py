# =============================================================================
# File Name   : crontab/register_verdict_observe_agent.py
# Purpose     : stock_agent/verdict_observe_agent.py 를 KST 평일 08:40 에 하루 한 번
#               실행하도록 현재 계정 crontab 에 등록하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-14
# Description : 채점 문서의 20·60거래일 사후 판정을 자동으로 기록하려면 매일 한 번
#               판정 에이전트가 돌아야 한다. 사람이 직접 하면 결국 안 하게 되므로 예약한다.
#               crontab/register_korea_daily_report_agent.py 와 같은 구조·같은 안전 원칙이다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261214 | Claude | 신규 작성. 채점 에이전트(08:10) 뒤인 08:40 으로 잡아 그날 채점이
#                     끝난 뒤 판정이 돌게 한다. 첫 실제 판정은 2026-12-07 채점분의
#                     20거래일이 지나는 2027년 1월 초에 나온다.
# =============================================================================
"""사후 판정 에이전트의 crontab 예약 등록.

실행 모드 (argv 1개 또는 표준입력 첫 줄)
    preview : 아무것도 쓰지 않는다. 추가될 줄만 계산해 보여 준다.
    install : 실제 등록. 우리 줄이 하나도 없을 때만 맨 끝에 붙인다.

안전 원칙 (register_korea_daily_report_agent.py 와 같다)
    - 우리 줄(표식 MARK 또는 우리 스크립트 경로가 든 주석 아닌 줄) 외에는 바꾸지 않는다.
    - 변경 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 백업한다(원본 보존).
    - 적용 직전 다시 읽어 조회 시점과 다르면 적용하지 않는다(동시 변경 방지).
    - 적용 후 재조회해 계산한 전문과 같은지 대조한다(증빙).
    - 이미 같은 줄이 있으면 아무것도 하지 않는다(재실행 안전).

예약 시각을 08:40 으로 잡은 이유
    채점 에이전트가 08:10 에 그날 문서를 만든다. 판정은 과거 문서를 대상으로 하므로
    순서 의존은 없지만, 같은 아침에 몰아서 돌려 로그를 한곳에서 보게 한다.
    평일(1-5)만 도는 이유는 주말에는 새 거래일이 생기지 않아 판정할 것이 없기 때문이다.
    공휴일에는 헛돌지만 판정 대상이 없으면 즉시 끝나므로 해가 없다.
"""
from __future__ import annotations

import json
import os
import pwd
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
KST = ZoneInfo("Asia/Seoul")

# 우리 예약을 식별하는 표식. 이 문자열(또는 스크립트 경로)로만 우리 줄을 찾는다.
MARK = "# sps-verdict-observe-agent"
# CRON_TZ 는 이후 줄에만 영향을 주므로 처음 등록할 때 맨 끝에 우리 예약과 함께 붙인다.
TZ_LINE = "CRON_TZ=Asia/Seoul"
# 판정 에이전트 로그 폴더. 에이전트가 직접 만들지만 cron 이 먼저 돌 수도 있어 미리 만든다.
LOG_DIR = ROOT / "logs" / "verdict_observe"
# 이 등록 에이전트의 체크포인트 폴더.
STATE_DIR = ROOT / "logs" / "register_verdict_observe_agent"
MODES = ("preview", "install")
ACCOUNT = "jeaje"   # register_korea_daily_report_agent.py 와 같은 계정 조건


def entry(schedule: str) -> str:
    """cron 시각 필드(분 시 일 월 요일)를 받아 우리 예약 한 줄을 만든다."""
    return (f"{schedule} cd {ROOT} && {ROOT}/venv/bin/python "
            f"{ROOT}/stock_agent/verdict_observe_agent.py "
            f">> {LOG_DIR}/cron.log 2>&1 {MARK}")


ENTRY = entry("40 8 * * 1-5")   # 평일 08:40 KST


# ---------------------------------------------------------------------------
# crontab 조회·계산 함수
# ---------------------------------------------------------------------------
def current() -> str:
    """현재 계정의 crontab 내용을 읽는다. '예약 없음'(빈 문자열)과 조회 실패(예외)를 구분한다."""
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode == 0:
        return result.stdout
    if result.returncode == 1 and "no crontab for" in result.stderr:
        return ""
    raise RuntimeError("crontab 조회 실패")


def ours(text: str) -> list[str]:
    """주석이 아닌 줄 중 우리 표식이나 우리 스크립트 경로가 들어간 줄을 찾는다."""
    return [line for line in text.splitlines()
            if not line.lstrip().startswith("#")
            and (MARK in line or "/verdict_observe_agent.py" in line)]


def installed(text: str) -> str:
    """처음 등록: 우리 줄이 하나도 없을 때만 맨 끝에 CRON_TZ + ENTRY 를 붙인 새 전문을 돌려준다.

    우리 줄이 이미 있으면(다른 시각 포함) 충돌이므로 ValueError 로 멈춘다.
    뒤에 다른 줄이 없으므로 CRON_TZ 가 다른 예약의 해석을 바꾸지 않는다.
    """
    matches = ours(text)
    if matches:
        raise ValueError(f"기존 사후 판정 예약과 충돌: {matches}")
    tail = ("" if not text or text.endswith("\n") else "\n") + TZ_LINE + "\n" + ENTRY + "\n"
    return text + tail


def plan(mode: str, text: str) -> str:
    """모드에 맞는 변경 후 crontab 전문을 계산한다. 잘못된 모드는 ValueError."""
    if mode in MODES:
        return installed(text)
    raise ValueError(f"모드는 {MODES} 중 하나여야 합니다: {mode!r}")


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    started_at: str    # 실행 시작 시각(ISO, KST). 백업 파일 이름에 쓴다.
    mode: str          # MODES 중 하나
    old: str           # 조회한 현재 crontab 전문
    matches: list      # 우리 줄 목록(ours 결과)
    updated: str       # 적용할 새 crontab 전문(plan 결과)
    backup: str        # 백업 파일 경로
    after: str         # 적용 후 재조회한 crontab 전문
    result: dict       # 마지막에 출력하는 결과 요약


# 모드·계정을 검증하고 현재 crontab 과 우리 줄을 읽는다.
def inspect_node(state: AgentState) -> dict:
    """모드와 실행 계정을 검증한 뒤 현재 crontab 과 우리 줄 목록을 상태에 넣는다."""
    if state.get("mode") not in MODES:
        raise ValueError(f"모드는 {MODES} 중 하나여야 합니다: {state.get('mode')!r}")
    if pwd.getpwuid(os.getuid()).pw_name != ACCOUNT:
        raise PermissionError(f"{ACCOUNT} 계정 필요")
    old = current()
    return {"old": old, "matches": ours(old)}


def route_after_inspect(state: AgentState) -> str:
    """분기 한 곳: 이미 같은 줄이면 'already', 미리보기면 'preview', 그 외는 'apply'."""
    if state.get("matches") == [ENTRY]:
        return "already"
    if state.get("mode") == "preview":
        return "preview"
    return "apply"


# 이미 같은 줄이 등록돼 있으면 아무것도 하지 않는다(재실행 안전).
def already_node(state: AgentState) -> dict:
    """변경 없이 '이미 동일' 결과를 남긴다."""
    return {"result": dict(status="이미 동일", entry=ENTRY, changed=False)}


# 미리보기: 바뀔 내용만 계산해 보여 준다. crontab 은 쓰지 않는다.
def preview_node(state: AgentState) -> dict:
    """plan() 으로 변경 후 전문을 계산하고 추가될 줄만 결과에 남긴다."""
    updated = plan(state["mode"], state["old"])
    return {"result": dict(status="미리보기", changed=False, add=[TZ_LINE, ENTRY],
                           lines_before=len(state["old"].splitlines()),
                           lines_after=len(updated.splitlines()))}


# 실제 변경 전에 새 전문을 계산한다. 조건이 맞지 않으면 여기서 멈춘다.
def plan_node(state: AgentState) -> dict:
    """install 의 변경 후 전문을 계산한다(ValueError 면 아무것도 쓰지 않고 종료)."""
    return {"updated": plan(state["mode"], state["old"])}


# 원본 보존: 변경 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 남긴다.
def backup_node(state: AgentState) -> dict:
    """백업 파일을 쓰고, cron 이 먼저 돌아도 되도록 판정 로그 폴더를 미리 만든다."""
    stamp = datetime.fromisoformat(state["started_at"]).strftime("%Y%m%d_%H%M%S")
    backup = Path.home() / f"crontab_backup_{stamp}.txt"
    backup.write_text(state["old"], encoding="utf-8")
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    return {"backup": str(backup)}


# 적용 직전에 다시 읽어 다른 변경이 없을 때만 새 전문을 쓴다.
def apply_node(state: AgentState) -> dict:
    """crontab 을 다시 읽어 조회 시점과 같을 때만 'crontab -' 로 새 전문을 쓴다."""
    if current() != state["old"]:
        raise RuntimeError("변경 중 다른 예약 변경 감지 — 적용하지 않음")
    subprocess.run(["crontab", "-"], input=state["updated"], text=True, check=True)
    return {}


# 적용 후 재조회로 기대값과 대조한다(증빙).
def verify_node(state: AgentState) -> dict:
    """crontab -l 재조회 결과가 계산한 전문과 같은지 확인하고 결과를 남긴다."""
    after = current()
    if after != state["updated"]:
        raise RuntimeError("적용 후 재조회 불일치")
    return {"after": after, "result": dict(status="적용 완료", changed=True, entry=ENTRY,
                                           mode=state["mode"], backup=state["backup"])}


# 조회 → (이미 등록 | 미리보기 | 변경 계획 → 백업 → 적용 → 검증) 으로 분기한다.
def build_app(conn):
    """예약 등록 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      inspect_crontab 뒤 — 이미 같은 줄이면 그대로 종료, preview 는 출력만,
      install 은 계획 → 백업 → 적용 → 검증으로 간다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node("inspect_crontab", inspect_node)
    workflow.add_node("report_already_registered", already_node)
    workflow.add_node("report_preview", preview_node)
    workflow.add_node("plan_change", plan_node)
    workflow.add_node("backup_crontab", backup_node)
    workflow.add_node("apply_crontab", apply_node)
    workflow.add_node("verify_crontab", verify_node)
    workflow.set_entry_point("inspect_crontab")
    workflow.add_conditional_edges("inspect_crontab", route_after_inspect,
                                   {"already": "report_already_registered",
                                    "preview": "report_preview",
                                    "apply": "plan_change"})
    workflow.add_edge("report_already_registered", END)
    workflow.add_edge("report_preview", END)
    workflow.add_edge("plan_change", "backup_crontab")
    workflow.add_edge("backup_crontab", "apply_crontab")
    workflow.add_edge("apply_crontab", "verify_crontab")
    workflow.add_edge("verify_crontab", END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> None:
    """모드를 읽어 그래프를 한 번 실행하고 결과(JSON)와 재조회 전문을 출력한다.

    모드는 argv 1개 또는 표준입력 첫 줄(Harness input_text)로 받는다.
    """
    mode = sys.argv[1] if len(sys.argv) == 2 else sys.stdin.readline().strip()
    if mode not in MODES:
        raise SystemExit(f"{' / '.join(MODES)} 중 하나 필요")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = {"configurable": {"thread_id": f"cron-{uuid4()}"}}   # 재개하지 않으므로 매번 새 ID
    with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
        result = build_app(conn).invoke(
            {"started_at": datetime.now(KST).isoformat(), "mode": mode}, config)
    print(json.dumps(result.get("result") or {}, ensure_ascii=False))
    if result.get("after"):
        print("--- crontab -l 재조회 ---")
        print(result["after"], end="")


if __name__ == "__main__":
    main()
