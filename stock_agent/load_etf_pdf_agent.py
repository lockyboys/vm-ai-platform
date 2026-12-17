# =============================================================================
# File Name   : stock_agent/load_etf_pdf_agent.py
# Purpose     : ETF 구성종목(PDF) JSON 파일을 MongoDB stock_etf_pdf 컬렉션에 3중 저장하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : 사용자가 KRX [13108] PDF 화면에서 내려받은 CSV 를 파싱해 둔 JSON 파일
#               (stock_agent/data/kodex200_pdf_*.json)을 읽어, korea_daily_report_agent.save_triple 로
#               sp_execution_history + MongoDB 문서 + sp_object_execution_link 를 한 번에 저장한다.
#               가치 점수 비교 모집단(KODEX200 실제 구성종목)과 포트폴리오 분석의 원천 자료가 된다.
# 선행 조건   : register_etf_pdf_object_agent.py 로 컬렉션 Object 가 먼저 등록돼 있어야 한다
#               (save_triple 의 registered_objects 가 미등록이면 RuntimeError).
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: KODEX200 구성종목 6개 열 전체를 DB 에 저장).
# =============================================================================
"""ETF 구성종목(PDF) 적재 에이전트.

LangGraph 구성 (이 파일의 build_app)
    read_file ─┬─(이미 저장됨: 같은 etf_code+base_date 문서 존재) → report_exists → END
               └─(신규)                                           → save_triple → verify → END
    체크포인트: logs/load_etf_pdf_agent/checkpoints.sqlite

데이터 파일 선택
- stock_agent/data/kodex200_pdf_*.json 중 파일명이 가장 최근인 것을 읽는다(KOSPI200 6·12월 갱신 때
  새 파일만 떨어뜨리면 된다). 실제로 읽은 파일 경로를 출력한다(어떤 자료를 넣는지 증빙).

안전 원칙
- MongoDB·MariaDB(Repository) 쓰기가 일어나므로 dry-run 으로 먼저 확인하고 사용자 승인 후 실행한다.
- 같은 (etf_code, base_date) 문서가 이미 있으면 다시 넣지 않는다(중복 스냅샷 방지).
- JSON 파일 값을 지어내지 않고 그대로 저장한다. 파일이 없으면 이유만 남기고 끝낸다.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = ROOT / "stock_agent" / "data"
DATA_GLOB = "kodex200_pdf_*.json"          # 파일명이 가장 최근인 것을 읽는다
STATE_DIR = ROOT / "logs" / "load_etf_pdf_agent"

COLLECTION = "stock_etf_pdf"               # register_etf_pdf_object_agent.COLLECTION_NAME 과 같아야 한다
OBJECT_CODE = "MONGODB_STOCK_ETF_PDF"      # register_etf_pdf_object_agent.OBJECT_CODE 와 같아야 한다
PROGRAM_ID = "STOCK_ETF_PDF_LOAD"          # 이 적재 프로그램(등록 PROGRAM_ID 와 다름)

# save_triple 이 저장 시 _id·mongodb_*_id·created_* 를 더한다. 문서에는 아래 업무 필드만 담는다.
BUSINESS_KEYS = ("etf_code", "etf_name", "base_date", "source",
                 "columns", "constituent_count", "weight_sum", "constituents", "cash")


class AgentState(TypedDict, total=False):
    """적재 상태. document 는 파일에서 읽은 업무 필드만, saved 는 save_triple 결과."""
    data_file: str
    document: dict
    exists: bool
    saved: dict


def latest_data_file() -> Path | None:
    """data 폴더에서 파일명이 가장 최근인 kodex200_pdf_*.json 을 돌려준다. 없으면 None."""
    files = sorted(DATA_DIR.glob(DATA_GLOB))
    return files[-1] if files else None


def load_document(path: Path) -> dict:
    """JSON 을 읽어 업무 필드(BUSINESS_KEYS)만 추린다. 다른 키는 저장하지 않는다."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return {k: raw[k] for k in BUSINESS_KEYS if k in raw}


# 파일을 읽고 같은 (etf_code, base_date) 문서가 이미 있는지 확인한다.
def read_node(state: AgentState) -> dict:
    """최신 JSON 을 읽어 document 를 만들고, 기존 문서 존재 여부를 state['exists'] 에 넣는다."""
    from stock_agent.korea_daily_report_agent import open_mongodb
    path = latest_data_file()
    if path is None:
        print(json.dumps(dict(error="데이터 파일 없음", glob=str(DATA_DIR / DATA_GLOB)), ensure_ascii=False))
        return {"document": {}, "exists": False, "data_file": ""}
    document = load_document(path)
    mongodb = open_mongodb()
    try:
        exists = mongodb.get_collection(COLLECTION).count_documents(
            {"etf_code": document.get("etf_code"), "base_date": document.get("base_date")}, limit=1) > 0
    finally:
        mongodb.close()
    print(json.dumps(dict(data_file=str(path.relative_to(ROOT)),
                          etf_code=document.get("etf_code"), base_date=document.get("base_date"),
                          constituent_count=document.get("constituent_count"), exists=exists),
                     ensure_ascii=False))
    return {"data_file": str(path.relative_to(ROOT)), "document": document, "exists": exists}


def route_after_read(state: AgentState) -> str:
    """분기 한 곳: 문서가 비었거나 이미 있으면 'exists', 신규면 'save'."""
    return "exists" if (state.get("exists") or not state.get("document")) else "save"


def report_exists_node(state: AgentState) -> dict:
    """이미 저장돼 있거나 파일이 없어 아무것도 쓰지 않았음을 알린다."""
    print(json.dumps(dict(skipped=True,
                          reason="이미 저장됨" if state.get("exists") else "데이터 파일 없음",
                          data_file=state.get("data_file")), ensure_ascii=False))
    return {}


# sp_execution_history + MongoDB 문서 + sp_object_execution_link 를 한 번에 저장한다.
def save_node(state: AgentState) -> dict:
    """korea_daily_report_agent.save_triple 을 이 컬렉션 값으로 호출한다.

    세 저장이 모두 성공할 때만 MariaDB commit 한다. 실패하면 그 안에서 rollback·보상 삭제가 끝난다.
    """
    from stock_agent.korea_daily_report_agent import save_triple
    saved = save_triple(state["document"], COLLECTION, OBJECT_CODE, PROGRAM_ID)
    print(json.dumps(dict(saved=saved), ensure_ascii=False, default=str))
    return {"saved": saved}


# 저장한 문서를 다시 읽어 구성종목 수를 대조한다(증빙).
def verify_node(state: AgentState) -> dict:
    """document_id 로 다시 읽어 constituents 길이와 weight_sum 을 출력한다."""
    from stock_agent.korea_daily_report_agent import open_mongodb
    doc_id = (state.get("saved") or {}).get("document_id")
    mongodb = open_mongodb()
    try:
        doc = mongodb.get_collection(COLLECTION).find_one({"_id": doc_id}) if doc_id else None
    finally:
        mongodb.close()
    if not doc:
        print(json.dumps(dict(verified=False, document_id=doc_id), ensure_ascii=False))
        return {}
    print(json.dumps(dict(verified=True, document_id=doc_id,
                          constituents=len(doc.get("constituents") or []),
                          weight_sum=doc.get("weight_sum"),
                          program_id=doc.get("program_id")), ensure_ascii=False, default=str))
    return {}


# 읽기 → (이미 저장 | 저장 → 검증) 으로 분기한다.
def build_app(conn):
    """적재 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳: read_file 뒤 — 이미 저장됐거나 파일이 없으면 report_exists, 신규면 save_triple → verify.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node("read_file", read_node)
    workflow.add_node("report_exists", report_exists_node)
    workflow.add_node("save_triple", save_node)
    workflow.add_node("verify", verify_node)
    workflow.set_entry_point("read_file")
    workflow.add_conditional_edges("read_file", route_after_read,
                                   {"exists": "report_exists", "save": "save_triple"})
    workflow.add_edge("report_exists", END)
    workflow.add_edge("save_triple", "verify")
    workflow.add_edge("verify", END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main(thread_id: str | None = None) -> None:
    """그래프를 실행한다. thread_id 를 주지 않으면 실행마다 새 ID(이전 체크포인트 재사용 안 함)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config_dict = {"configurable": {"thread_id": thread_id or f"load-etf-pdf-{uuid4()}"}}
    with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
        app = build_app(conn)
        app.invoke(None if app.get_state(config_dict).next else {}, config_dict)


if __name__ == "__main__":
    main()
