# =============================================================================
# File Name   : crontab/register_korea_daily_report_agent.py
# Purpose     : 한국 20종목 채점 보고서 에이전트의 crontab 예약을 등록·시각 변경하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-08
# Description : stock_agent/korea_daily_report_agent.py 를 KST 08:10 에 하루 한 번 실행하도록
#               jeaje 계정 crontab 에 한 줄을 등록하거나, 기존 07:00 줄을 08:10 으로 바꾼다.
#               기존 예약을 보존하고, 변경 전 백업과 변경 후 재조회로 증빙한다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261208 | CLAUDE | 최초 작성. register_global_stock_agent.py 의 절차를 따르고 백업을 추가.
# 20261213 | CLAUDE | 사용자 요청: 실행 시각 07:00 → 08:10. KRX 공식 Open API 가 전 영업일 자료를
#                     08:00 에 갱신하므로 07:00 실행에서는 KRX 종가 대조가 항상 '자료 없음'이었다.
#                     reschedule / reschedule-preview 모드 추가.
# 20261213 | CLAUDE | 사용자 요청: LangGraph 에이전트(build_app)로 전환하고 주석을 현행화.
#                     조회 → (이미 등록 | 미리보기 | 변경 계획 → 백업 → 적용 → 검증) 으로 분기한다.
# =============================================================================
"""한국 20종목 채점 보고서 crontab 예약 에이전트.

왜 이 파일이 따로 있나
    crontab/register_global_stock_agent.py 는 6개 시장 보고서(global_stock_agent)용이고
    그 예약은 2026-12-07 에 사용자가 주석 처리해 멈춰 뒀다. 국내 전용 보고서는
    별개 프로그램이므로 예약도 따로 둔다. 다른 스크립트는 고치지 않는다.

예약 시각 (2026-12-13 사용자 승인)
    CRON_TZ=Asia/Seoul 과 '10 8 * * *' (KST 08:10). 서버 시간대가 UTC 여도 KST 로 돈다.
    - 08:10 인 이유: KRX 공식 Open API(stk_bydd_trd)가 전 영업일 자료를 08:00 에 갱신한다(10분 여유).
    - CRON_TZ 는 그 줄 이후의 모든 예약에 적용되므로, 처음 등록할 때는 반드시 crontab '맨 끝'에
      CRON_TZ 와 우리 예약을 붙인다. 시각 변경은 우리 줄 한 줄만 제자리에서 바꾸므로 CRON_TZ 위치는 그대로다.

실행 모드 (Harness 의 input_text 또는 argv 1개로 넘긴다)
    preview             : 처음 등록할 때 추가할 두 줄만 보여 준다. crontab 을 바꾸지 않는다.
    install             : 백업 후 맨 끝에 CRON_TZ + 08:10 예약을 붙이고 재조회로 확인한다.
    reschedule-preview  : 기존 07:00 줄을 08:10 줄로 바꿀 내용만 보여 준다. crontab 을 바꾸지 않는다.
    reschedule          : 백업 후 기존 07:00 줄 '한 줄만' 08:10 줄로 바꾸고 재조회로 확인한다.
                          기존 줄이 정확히 OLD_ENTRY 와 같고 1건일 때만 바꾼다. 다르면 멈춘다.

LangGraph 구성 (build_app 참고)
    inspect_crontab ─┬─(이미 08:10 등록)    → report_already_registered → END
                     ├─(preview 계열)       → report_preview → END
                     └─(install/reschedule) → plan_change → backup_crontab → apply_crontab
                                               → verify_crontab → END
    체크포인트: logs/register_korea_daily_report_agent/checkpoints.sqlite.
    crontab 쓰기는 같은 실행을 재개하면 위험하므로 실행마다 새 thread_id 를 쓴다(재개하지 않는다).

안전 원칙
    - 우리 줄(표식 MARK 또는 korea_daily_report_agent.py 경로가 든 주석 아닌 줄) 외에는 바꾸지 않는다.
    - 비슷하지만 다른 줄이 있으면 사람이 판단해야 하므로 자동으로 고치지 않고 멈춘다.
    - 적용 직전에 crontab 을 다시 읽어 그 사이 다른 변경이 있었는지 확인한다.
    - 적용 후 재조회해서 기대한 내용과 같지 않으면 실패로 보고한다.
    - 변경 전 crontab 전문은 홈 디렉터리 crontab_backup_YYYYmmdd_HHMMSS.txt 로 남긴다(원본 보존).
    - jeaje 계정에서만 동작한다(다른 계정의 예약을 건드리지 않는다).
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
MARK = "# sps-korea-daily-report-agent"
# CRON_TZ 는 이후 줄에만 영향을 주므로 처음 등록할 때 맨 끝에 우리 예약과 함께 붙인다.
TZ_LINE = "CRON_TZ=Asia/Seoul"
# 보고서 에이전트 로그 폴더. 에이전트가 직접 만들지만 cron 이 먼저 돌 수도 있어 미리 만든다.
LOG_DIR = ROOT / "logs" / "korea_daily_report_agent"
# 이 등록 에이전트의 체크포인트 폴더.
STATE_DIR = ROOT / "logs" / "register_korea_daily_report_agent"
MODES = ("preview", "install", "reschedule-preview", "reschedule")
ACCOUNT = "jeaje"   # register_global_stock_agent.py 와 같은 계정 조건


def entry(schedule: str) -> str:
    """cron 시각 필드(분 시 일 월 요일)를 받아 우리 예약 한 줄을 만든다.

    2026-12-09 LuckyBoys 요청: 폴더명 오타 stack_agent → stock_agent 로 변경(경로만 교체).
    """
    return (f"{schedule} cd {ROOT} && {ROOT}/venv/bin/python "
            f"{ROOT}/stock_agent/korea_daily_report_agent.py "
            f">> {LOG_DIR}/cron.log 2>&1 {MARK}")


# 2026-12-13: 08:10 으로 변경(KRX 08:00 갱신 + 10분 여유). OLD_ENTRY 는 바꾸기 전 줄(대조용).
ENTRY = entry("10 8 * * *")
OLD_ENTRY = entry("0 7 * * *")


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
            and (MARK in line or "/korea_daily_report_agent.py" in line)]


def rescheduled(text: str) -> str:
    """crontab 전문에서 OLD_ENTRY 한 줄만 ENTRY 로 바꾼 새 전문을 돌려준다.

    우리 줄이 정확히 OLD_ENTRY 1건이 아니면 사람이 판단해야 하므로 ValueError 로 멈춘다.
    다른 줄(주석·CRON_TZ·다른 예약)은 글자 하나 바꾸지 않는다.
    """
    matches = ours(text)
    if matches != [OLD_ENTRY]:
        raise ValueError(f"바꿀 수 있는 07:00 예약이 정확히 1건이 아님: {matches}")
    lines = text.split("\n")
    if lines.count(OLD_ENTRY) != 1:
        raise ValueError("07:00 예약 줄이 정확히 1건이 아님")
    lines[lines.index(OLD_ENTRY)] = ENTRY
    return "\n".join(lines)


def installed(text: str) -> str:
    """처음 등록: 우리 줄이 하나도 없을 때만 맨 끝에 CRON_TZ + ENTRY 를 붙인 새 전문을 돌려준다.

    우리 줄이 이미 있으면(다른 시각 포함) 충돌이므로 ValueError 로 멈춘다.
    뒤에 다른 줄이 없으므로 CRON_TZ 가 다른 예약의 해석을 바꾸지 않는다.
    """
    matches = ours(text)
    if matches:
        raise ValueError(f"기존 국내 보고서 예약과 충돌: {matches}")
    tail = ("" if not text or text.endswith("\n") else "\n") + TZ_LINE + "\n" + ENTRY + "\n"
    return text + tail


def plan(mode: str, text: str) -> str:
    """모드에 맞는 변경 후 crontab 전문을 계산한다. 잘못된 모드는 ValueError."""
    if mode in ("install", "preview"):
        return installed(text)
    if mode in ("reschedule", "reschedule-preview"):
        return rescheduled(text)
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
    """분기 한 곳: 이미 08:10 줄이면 'already', 미리보기 모드면 'preview', 그 외는 'apply'."""
    if state.get("matches") == [ENTRY]:
        return "already"
    if state.get("mode", "").endswith("preview"):
        return "preview"
    return "apply"


# 이미 같은 줄이 등록돼 있으면 아무것도 하지 않는다(재실행 안전).
def already_node(state: AgentState) -> dict:
    """변경 없이 '이미 동일' 결과를 남긴다."""
    return {"result": dict(status="이미 동일", entry=ENTRY, changed=False)}


# 미리보기: 바뀔 내용만 계산해 보여 준다. crontab 은 쓰지 않는다.
def preview_node(state: AgentState) -> dict:
    """plan() 으로 변경 후 전문을 계산하고 추가·변경될 줄만 결과에 남긴다."""
    updated = plan(state["mode"], state["old"])
    detail = (dict(add=[TZ_LINE, ENTRY]) if state["mode"] == "preview"
              else dict(before=OLD_ENTRY, after=ENTRY))
    return {"result": dict(status="미리보기", changed=False, **detail,
                           lines_before=len(state["old"].splitlines()),
                           lines_after=len(updated.splitlines()))}


# 실제 변경 전에 새 전문을 계산한다. 조건이 맞지 않으면 여기서 멈춘다.
def plan_node(state: AgentState) -> dict:
    """install/reschedule 의 변경 후 전문을 계산한다(ValueError 면 아무것도 쓰지 않고 종료)."""
    return {"updated": plan(state["mode"], state["old"])}


# 원본 보존: 변경 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 남긴다.
def backup_node(state: AgentState) -> dict:
    """백업 파일을 쓰고, cron 이 먼저 돌아도 되도록 보고서 로그 폴더를 미리 만든다."""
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
    """예약 등록·변경 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      inspect_crontab 뒤 — 이미 08:10 줄이면 그대로 종료, preview 계열은 출력만,
      install/reschedule 은 계획 → 백업 → 적용 → 검증으로 간다.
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
