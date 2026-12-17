# =============================================================================
# File Name   : crontab/disable_global_stock_agent_cron_agent.py
# Purpose     : 07:20 global_stock_agent 크론 한 줄을 주석 처리(#)하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : 2026-12-13 확인 — global_stock_agent 헤더는 '12-07부터 멈춤'인데 crontab 에는
#               '20 7 * * *' 줄이 살아 있었고, 매일 Gemini 403(결제 계정 문제)으로 실패 중이었다.
#               사용자 지시: "백업한 뒤 그 한 줄 앞에만 #을 붙여서 처리할 것".
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청)
# =============================================================================
"""global_stock_agent 크론 비활성화 에이전트.

실행 모드 (Harness input_text 또는 argv 1개)
    preview : 주석 처리될 줄만 보여 준다. crontab 을 바꾸지 않는다.
    apply   : 백업 → 대상 줄 '한 줄만' 앞에 '#' 를 붙인다 → 재조회로 확인한다.

LangGraph 구성 (build_app 참고)
    inspect_crontab ─┬─(이미 주석 처리됨) → report_already_disabled → END
                     ├─(preview)          → report_preview → END
                     └─(apply)            → plan_change → backup_crontab → apply_crontab → verify_crontab → END

안전 원칙
    - 대상 줄(TARGET)이 정확히 1건일 때만 바꾼다. 아니면 멈춘다(사람이 판단).
    - 다른 줄은 글자 하나 바꾸지 않는다. 줄을 지우지 않고 '#' 만 붙인다(원본 보존, 되돌리기 쉬움).
    - 변경 전 전문을 ~/crontab_backup_YYYYmmdd_HHMMSS.txt 로 남긴다.
    - 적용 직전 재조회로 그 사이 변경이 없는지 확인하고, 적용 후 재조회로 기대값과 대조한다.
    - crontab 조회 함수(current)와 계정 조건(ACCOUNT)은 register_korea_daily_report_agent 것을 재사용한다.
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
sys.path.insert(0, str(ROOT))

from crontab.register_korea_daily_report_agent import ACCOUNT, current  # noqa: E402

KST = ZoneInfo("Asia/Seoul")
STATE_DIR = ROOT / "logs" / "disable_global_stock_agent_cron_agent"
MODES = ("preview", "apply")
# 2026-12-13 crontab -l 재조회로 확인한 실제 줄(그대로 대조한다).
TARGET = (f"20 7 * * * cd {ROOT} && {ROOT}/venv/bin/python {ROOT}/crontab/global_stock_agent.py "
          f">> {ROOT}/logs/global_stock_agent.log 2>&1 # sps-global-stock-agent")
DISABLED = "#" + TARGET


def disabled(text: str) -> str:
    """crontab 전문에서 TARGET 한 줄 앞에만 '#' 를 붙인 새 전문을 돌려준다.

    TARGET 이 정확히 1건이 아니면 ValueError(아무것도 바꾸지 않는다).
    """
    lines = text.split("\n")
    if lines.count(TARGET) != 1:
        raise ValueError(f"주석 처리할 07:20 global_stock_agent 줄이 정확히 1건이 아님: {lines.count(TARGET)}건")
    lines[lines.index(TARGET)] = DISABLED
    return "\n".join(lines)


class AgentState(TypedDict, total=False):
    started_at: str    # 실행 시작 시각(ISO, KST). 백업 파일 이름에 쓴다.
    mode: str          # MODES 중 하나
    old: str           # 조회한 현재 crontab 전문
    updated: str       # 적용할 새 전문
    backup: str        # 백업 파일 경로
    after: str         # 적용 후 재조회 전문
    result: dict       # 결과 요약


# 모드·계정을 검증하고 현재 crontab 을 읽는다.
def inspect_node(state: AgentState) -> dict:
    """모드와 실행 계정을 검증하고 현재 crontab 전문을 상태에 넣는다."""
    if state.get("mode") not in MODES:
        raise ValueError(f"모드는 {MODES} 중 하나여야 합니다: {state.get('mode')!r}")
    if pwd.getpwuid(os.getuid()).pw_name != ACCOUNT:
        raise PermissionError(f"{ACCOUNT} 계정 필요")
    return {"old": current()}


def route_after_inspect(state: AgentState) -> str:
    """분기: 이미 주석이고 살아 있는 줄이 없으면 'already', preview 면 'preview', 그 외 'apply'."""
    lines = state["old"].split("\n")
    if DISABLED in lines and TARGET not in lines:
        return "already"
    return "preview" if state["mode"] == "preview" else "apply"


def already_node(state: AgentState) -> dict:
    """변경 없이 '이미 주석 처리됨' 결과를 남긴다(재실행 안전)."""
    return {"result": dict(status="이미 주석 처리됨", changed=False)}


def preview_node(state: AgentState) -> dict:
    """바뀔 줄만 계산해 보여 준다. crontab 은 쓰지 않는다."""
    updated = disabled(state["old"])
    return {"result": dict(status="미리보기", changed=False, before=TARGET, after=DISABLED,
                           lines_before=len(state["old"].splitlines()), lines_after=len(updated.splitlines()))}


def plan_node(state: AgentState) -> dict:
    """새 전문을 계산한다(조건 불일치면 ValueError 로 아무것도 쓰지 않고 종료)."""
    return {"updated": disabled(state["old"])}


def backup_node(state: AgentState) -> dict:
    """변경 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 남긴다."""
    stamp = datetime.fromisoformat(state["started_at"]).strftime("%Y%m%d_%H%M%S")
    backup = Path.home() / f"crontab_backup_{stamp}.txt"
    backup.write_text(state["old"], encoding="utf-8")
    return {"backup": str(backup)}


def apply_node(state: AgentState) -> dict:
    """적용 직전에 다시 읽어 조회 시점과 같을 때만 'crontab -' 로 새 전문을 쓴다."""
    if current() != state["old"]:
        raise RuntimeError("변경 중 다른 예약 변경 감지 — 적용하지 않음")
    subprocess.run(["crontab", "-"], input=state["updated"], text=True, check=True)
    return {}


def verify_node(state: AgentState) -> dict:
    """crontab -l 재조회 결과가 계산한 전문과 같은지 확인한다(증빙)."""
    after = current()
    if after != state["updated"]:
        raise RuntimeError("적용 후 재조회 불일치")
    return {"after": after, "result": dict(status="적용 완료", changed=True, disabled_line=DISABLED,
                                           backup=state["backup"])}


# 조회 → (이미 처리 | 미리보기 | 계획 → 백업 → 적용 → 검증) 으로 분기한다.
def build_app(conn):
    """비활성화 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      inspect_crontab 뒤 — 이미 주석이면 종료, preview 는 출력만, apply 는 계획 → 백업 → 적용 → 검증.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node("inspect_crontab", inspect_node)
    workflow.add_node("report_already_disabled", already_node)
    workflow.add_node("report_preview", preview_node)
    workflow.add_node("plan_change", plan_node)
    workflow.add_node("backup_crontab", backup_node)
    workflow.add_node("apply_crontab", apply_node)
    workflow.add_node("verify_crontab", verify_node)
    workflow.set_entry_point("inspect_crontab")
    workflow.add_conditional_edges("inspect_crontab", route_after_inspect,
                                   {"already": "report_already_disabled",
                                    "preview": "report_preview",
                                    "apply": "plan_change"})
    workflow.add_edge("report_already_disabled", END)
    workflow.add_edge("report_preview", END)
    workflow.add_edge("plan_change", "backup_crontab")
    workflow.add_edge("backup_crontab", "apply_crontab")
    workflow.add_edge("apply_crontab", "verify_crontab")
    workflow.add_edge("verify_crontab", END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> None:
    """모드를 읽어 그래프를 한 번 실행하고 결과(JSON)와 재조회 전문을 출력한다."""
    mode = sys.argv[1] if len(sys.argv) == 2 else sys.stdin.readline().strip()
    if mode not in MODES:
        raise SystemExit(f"{' / '.join(MODES)} 중 하나 필요")
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = {"configurable": {"thread_id": f"cron-disable-{uuid4()}"}}   # 재개하지 않으므로 매번 새 ID
    with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
        result = build_app(conn).invoke({"started_at": datetime.now(KST).isoformat(), "mode": mode}, config)
    print(json.dumps(result.get("result") or {}, ensure_ascii=False))
    if result.get("after"):
        print("--- crontab -l 재조회 ---")
        print(result["after"], end="")


if __name__ == "__main__":
    main()
