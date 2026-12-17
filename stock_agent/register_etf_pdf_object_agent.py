# =============================================================================
# File Name   : stock_agent/register_etf_pdf_object_agent.py
# Purpose     : ETF 구성종목(PDF) MongoDB 컬렉션(stock_etf_pdf)의 Object 를
#               SPS Repository 에 등록하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : load_etf_pdf_agent.py 가 3중 저장(sp_execution_history + MongoDB 문서 +
#               sp_object_execution_link)으로 KODEX200 등 ETF 구성종목 스냅샷을 저장하려면
#               컬렉션 Object(sp_object·sp_entity·sp_attribute·sp_object_lifecycle)가 먼저
#               등록돼 있어야 한다(FK fk_sp_object_execution_attempt_object).
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: KODEX200 구성종목 전체(6개 열)를 DB 에 저장).
#                     register_stock_orchestrator_object_agent.py 와 같은 패턴 —
#                     자체 LangGraph 그래프로 원본 등록 함수를 호출만 하고 로직은 복제하지 않는다.
# =============================================================================
"""ETF 구성종목(PDF) 컬렉션 Object 등록 에이전트.

LangGraph 구성 (이 파일의 build_app)
    inspect_repository ─┬─(--preview)  → report_preview → END
                        ├─(이미 등록)   → sync_attributes → END
                        └─(처음)       → fix_entity_identifier → issue_identifiers
                                          → insert_repository_rows → verify_registration → END
    체크포인트: logs/register_etf_pdf_object/checkpoints.sqlite
    thread_id : preview 는 매번 새 ID, 실제 등록은 'register-MONGODB_STOCK_ETF_PDF'

재사용 (로직 복제 금지)
- 각 노드의 실제 처리(Repository·COMMENT 검증, ID 발급, 행 INSERT, SELECT 검증)는
  stock_agent/register_korea_score_object_agent.py 의 같은 이름 함수를 호출한다.
- 그 함수들은 실행 시점에 모듈 전역 상수(COLLECTION_NAME·OBJECT_CODE·OBJECT_NAME·OBJECT_DESCRIPTION·
  PROGRAM_ID·ATTRIBUTES)를 읽는다. 각 노드는 호출 직전에 configure() 로 그 상수를 이 파일 값으로 맞춘다.

실행 모드 (실행기가 허용하는 argv 는 --preview 하나)
    --preview  : 아무것도 쓰지 않는다. 필요한 Class Object 와 ERD, 중복 여부만 조회해 출력한다.
    (인자 없음): 실제 등록. 이미 등록돼 있으면 Object 를 다시 만들지 않고 Attribute 만 맞춘다(재실행 안전).

안전 원칙
- Repository(MariaDB STORY) 쓰기가 일어나므로 반드시 --preview 로 먼저 확인하고 사용자 승인 후 실행한다.
- 값을 지어내지 않고 Repository 에 있는 Class Object(MDB·MCO·MCM·EXECUTION_HISTORY)만 쓴다.
"""
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from stock_agent import register_korea_score_object_agent as base  # noqa: E402

STATE_DIR = ROOT / "logs" / "register_etf_pdf_object"   # 이 에이전트 전용 체크포인트 폴더
# ---------------------------------------------------------------------------
# 등록 대상 정의 — load_etf_pdf_agent.py 의 COLLECTION·OBJECT_CODE 와 반드시 같아야 한다.
# ---------------------------------------------------------------------------
COLLECTION_NAME = "stock_etf_pdf"
OBJECT_CODE = "MONGODB_STOCK_ETF_PDF"
OBJECT_NAME = f"MongoDB.{COLLECTION_NAME}"
OBJECT_DESCRIPTION = (
    "ETF 구성종목(PDF, Portfolio Deposit File) 스냅샷을 (ETF·기준일) 단위로 담는 MongoDB Collection Object. "
    "KRX 정보데이터시스템 [13108] PDF 화면의 6개 열(종목코드·구성종목명·주식수·평가금액·시가총액·시가총액 구성비중)을 "
    "그대로 보존한다. 가치 점수 비교 모집단(KODEX200 실제 구성종목)과 포트폴리오 분석의 원천 자료로 쓴다. "
    "KOSPI200 정기 변경(6·12월)에 맞춰 갱신한다."
)
PROGRAM_ID = "REGISTER_STOCK_ETF_PDF"

# load_etf_pdf_agent 가 실제로 저장하는 키와 1:1 로 맞춘다.
# (이름, 한글명, bson 타입, 길이, nullable, PK, 설명) — 원본 ATTRIBUTES 와 같은 형식.
ATTRIBUTES = [
    ("etf_code", "ETF 종목코드", "bson:string", 20, "N", "N", "KODEX200 은 069500. (ETF·기준일)이 문서 식별 단위."),
    ("etf_name", "ETF 종목명", "bson:string", 100, "N", "N", "예: KODEX 200."),
    ("base_date", "기준일(YYYY-MM-DD)", "bson:string", 10, "N", "N", "PDF 조회 기준 거래일."),
    ("source", "출처", "bson:string", 300, "N", "N", "KRX 정보데이터시스템 [13108] PDF. 수집 경로·일자를 적는다."),
    ("columns", "원본 열 이름", "bson:any", None, "N", "N", "KRX 화면 6개 열 이름 배열(원본 보존 증빙)."),
    ("constituent_count", "구성종목 수", "bson:int", None, "N", "N", "원화현금 제외 종목 수. KODEX200 은 약 200."),
    ("weight_sum", "비중 합계(%)", "bson:double", None, "N", "N", "구성종목+원화현금 비중 합(반올림). 100 근처."),
    ("constituents", "구성종목 배열", "bson:any", None, "N", "N",
     "종목별 {code, name, shares, eval_amt, mktcap, weight} 배열. KRX 6개 열을 1:1 로 담는다."),
    ("cash", "원화현금 행", "bson:any", None, "Y", "N", "KRD010010001 원화현금 1행(평가금액·주식수 없음). 없으면 null."),
    ("mongodb_database_id", "MongoDB Database Object ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_database_id 와 같은 값. MDB Object 의 object_id."),
    ("mongodb_collection_id", "MongoDB Collection Object ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_collection_id 와 같은 값. 이 컬렉션 Object 의 object_id."),
    ("mongodb_document_master_id", "MongoDB 문서 Master ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_document_master_id 와 같은 값. reserve_document_master_id 로 발급."),
    ("created_dt", "문서 생성 일시", "bson:date", None, "N", "N", "문서를 처음 저장한 시각."),
    ("created_by", "생성자", "bson:string", 99, "N", "N", "생성 시 항상 넣는다."),
    ("client_ip", "클라이언트 IP", "bson:string", 45, "N", "N", "생성 시 항상 넣는다."),
    ("program_id", "실행 프로그램", "bson:string", 150, "N", "N",
     "생성 시 항상 넣는다. load_etf_pdf_agent 의 PROGRAM_ID(STOCK_ETF_PDF_LOAD)."),
    ("updated_dt", "문서 수정 일시", "bson:date", None, "Y", "N", "실제 수정 시에만 넣는다."),
    ("updated_by", "수정자", "bson:string", 99, "Y", "N", "실제 수정 시에만 넣는다."),
    ("deleted_dt", "논리 삭제 일시", "bson:date", None, "Y", "N", "실제 논리 삭제 시에만 넣는다."),
    ("deleted_by", "삭제자", "bson:string", 99, "Y", "N", "실제 논리 삭제 시에만 넣는다."),
]


def configure() -> None:
    """원본 등록 모듈의 전역 상수를 ETF PDF 컬렉션 값으로 바꾼다(원본 함수가 호출 시점에 읽음, 멱등)."""
    base.COLLECTION_NAME = COLLECTION_NAME
    base.OBJECT_CODE = OBJECT_CODE
    base.OBJECT_NAME = OBJECT_NAME
    base.OBJECT_DESCRIPTION = OBJECT_DESCRIPTION
    base.PROGRAM_ID = PROGRAM_ID
    base.ATTRIBUTES = ATTRIBUTES


# ---------------------------------------------------------------------------
# LangGraph 노드 — 모두 configure() 후 원본 등록 함수를 호출한다(로직 복제 금지)
# ---------------------------------------------------------------------------
AgentState = base.AgentState   # 상태 키는 원본과 같다


def inspect_node(state: AgentState) -> dict:
    """COMMENT 문서화 검증과 등록 계획을 만든다(원본 inspect_node)."""
    configure()
    return base.inspect_node(state)


def route_after_inspect(state: AgentState) -> str:
    """분기 한 곳: preview 면 'preview', 이미 등록이면 'sync', 처음이면 'register'(원본 규칙)."""
    configure()
    return base.route_after_inspect(state)


def preview_node(state: AgentState) -> dict:
    """등록 계획만 출력한다(원본 preview_node)."""
    configure()
    return base.preview_node(state)


def sync_node(state: AgentState) -> dict:
    """Attribute 동기화(원본 sync_node)."""
    configure()
    return base.sync_node(state)


def fix_entity_node(state: AgentState) -> dict:
    """entity_id 발급 선언 보정(원본 fix_entity_node)."""
    configure()
    return base.fix_entity_node(state)


def issue_node(state: AgentState) -> dict:
    """ID 발급(원본 issue_node)."""
    configure()
    return base.issue_node(state)


def insert_node(state: AgentState) -> dict:
    """Repository 행 등록(원본 insert_node)."""
    configure()
    return base.insert_node(state)


def verify_node(state: AgentState) -> dict:
    """등록 검증(원본 verify_node)."""
    configure()
    return base.verify_node(state)


# 조회 → (preview | 동기화 | 보정 → 발급 → 등록 → 검증) 으로 분기한다.
def build_app(conn):
    """등록 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      inspect_repository 뒤 — preview 는 출력만, 이미 등록돼 있으면 Attribute 동기화,
      처음이면 보정 → 발급 → 등록 → 검증으로 간다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node("inspect_repository", inspect_node)
    workflow.add_node("report_preview", preview_node)
    workflow.add_node("sync_attributes", sync_node)
    workflow.add_node("fix_entity_identifier", fix_entity_node)
    workflow.add_node("issue_identifiers", issue_node)
    workflow.add_node("insert_repository_rows", insert_node)
    workflow.add_node("verify_registration", verify_node)
    workflow.set_entry_point("inspect_repository")
    workflow.add_conditional_edges("inspect_repository", route_after_inspect,
                                   {"preview": "report_preview",
                                    "sync": "sync_attributes",
                                    "register": "fix_entity_identifier"})
    workflow.add_edge("report_preview", END)
    workflow.add_edge("sync_attributes", END)
    workflow.add_edge("fix_entity_identifier", "issue_identifiers")
    workflow.add_edge("issue_identifiers", "insert_repository_rows")
    workflow.add_edge("insert_repository_rows", "verify_registration")
    workflow.add_edge("verify_registration", END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> None:
    """--preview 면 조회 결과만 출력하고, 인자가 없으면 실제 등록을 수행한다.

    실제 등록의 thread_id 는 OBJECT_CODE 로 고정해, 중간에 끊기면 같은 ID 로 이어서 돈다.
    """
    preview = "--preview" in sys.argv[1:]
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    thread_id = f"preview-{uuid4()}" if preview else f"register-{OBJECT_CODE}"
    config_dict = {"configurable": {"thread_id": thread_id}}
    try:
        with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
            app = build_app(conn)
            inputs = {"started_at": base.now_kst().isoformat(), "preview": preview}
            app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)
    finally:
        base._close_repository()


if __name__ == "__main__":
    main()
