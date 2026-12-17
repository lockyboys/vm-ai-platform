# =============================================================================
# File Name   : stock_agent/register_stock_orchestrator_object_agent.py
# Purpose     : 오케스트레이터 보고서 MongoDB 컬렉션(stock_orchestrator_report)의 Object 를
#               SPS Repository 에 등록하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : stock_orchestrator_agent.py 가 3중 저장(sp_execution_history + MongoDB 문서 +
#               sp_object_execution_link)을 하려면 컬렉션 Object(sp_object·sp_entity·sp_attribute·
#               sp_object_lifecycle)가 먼저 등록돼 있어야 한다(FK fk_sp_object_execution_attempt_object).
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: 등록 에이전트가 없으면 만들 것)
# 20261213 | Claude | 사용자 요청: 자체 LangGraph 그래프(build_app·노드·분기·SqliteSaver)로 재구성.
#                     노드는 원본 등록 함수를 호출만 하고 로직은 복제하지 않는다. 체크포인트 폴더 분리.
# =============================================================================
"""오케스트레이터 보고서 컬렉션 Object 등록 에이전트.

LangGraph 구성 (이 파일의 build_app)
    inspect_repository ─┬─(--preview)  → report_preview → END
                        ├─(이미 등록)   → sync_attributes → END
                        └─(처음)       → fix_entity_identifier → issue_identifiers
                                          → insert_repository_rows → verify_registration → END
    체크포인트: logs/register_stock_orchestrator_object/checkpoints.sqlite
    thread_id : preview 는 매번 새 ID, 실제 등록은 'register-MONGODB_STOCK_ORCHESTRATOR_REPORT'
                (중간에 끊기면 같은 ID 로 다시 불러 끝난 노드를 건너뛰고 이어서 돈다).

재사용 (로직 복제 금지)
- 각 노드의 실제 처리(Repository·COMMENT 검증, ID 발급, 행 INSERT, SELECT 검증)는
  stock_agent/register_korea_score_object_agent.py 의 같은 이름 함수를 호출한다.
- 그 함수들은 실행 시점에 모듈 전역 상수(COLLECTION_NAME·OBJECT_CODE·OBJECT_NAME·OBJECT_DESCRIPTION·
  PROGRAM_ID·ATTRIBUTES)를 읽는다. 각 노드는 호출 직전에 configure() 로 그 상수를 이 파일 값으로 맞춘다
  (체크포인트에서 재개해 노드 하나만 다시 돌 때도 같은 값이 보장된다).
  2026-12-13 source_search 로 원본에 컬렉션 이름 하드코딩이 없음을 확인했다.

실행 모드 (실행기가 허용하는 argv 는 --preview 하나)
    --preview  : 아무것도 쓰지 않는다. 필요한 Class Object 와 ERD, 중복 여부만 조회해 출력한다.
    (인자 없음): 실제 등록. 이미 등록돼 있으면 Object 를 다시 만들지 않고 Attribute 만 맞춘다(재실행 안전).

안전 원칙
- Repository(MariaDB STORY) 쓰기가 일어나므로 반드시 --preview 로 먼저 확인하고 사용자 승인 후 실행한다.
- 테이블·필드 COMMENT 문서화 여부는 원본 inspect 단계의 assert_schema_documented 가 검증한다.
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

STATE_DIR = ROOT / "logs" / "register_stock_orchestrator_object"   # 이 에이전트 전용 체크포인트 폴더
# ---------------------------------------------------------------------------
# 등록 대상 정의 — stock_orchestrator_agent.py 의 COLLECTION·OBJECT_CODE 와 반드시 같아야 한다.
# ---------------------------------------------------------------------------
COLLECTION_NAME = "stock_orchestrator_report"
OBJECT_CODE = "MONGODB_STOCK_ORCHESTRATOR_REPORT"
OBJECT_NAME = f"MongoDB.{COLLECTION_NAME}"
OBJECT_DESCRIPTION = (
    "주식 오케스트레이터(stock_orchestrator_agent) 실행 1회당 보고서 1건을 담는 MongoDB Collection Object. "
    "한국 채점 결과에 A 기준(75점)을 적용한 판정, 보유 종목 점검, 주간 백테스트 요약, 텔레그램 발송 본문을 저장한다. "
    "하드 제외 자료 미확보로 75점 이상은 '조건부 통과'이며 확정 선정이 아니다."
)
PROGRAM_ID = "REGISTER_STOCK_ORCHESTRATOR_REPORT"

# 오케스트레이터가 실제로 저장하는 키와 1:1 로 맞춘다.
# (이름, 한글명, bson 타입, 길이, nullable, PK, 설명) — 원본 ATTRIBUTES 와 같은 형식.
ATTRIBUTES = [
    ("_id", "실행 시도 식별자", "bson:string", 99, "N", "Y",
     "문서 식별자. sp_execution_history.execution_history_id 및 "
     "sp_object_execution_link.object_attempt_id 와 같은 값. 실행 1회당 문서 1건."),
    ("run_date", "실행 기준일", "bson:string", 10, "N", "N",
     "실행일 YYYY-MM-DD. 같은 날 중복 발송을 막는 조회 키."),
    ("run_at_kst", "실행 시각(KST)", "bson:string", 32, "N", "N", "오케스트레이터 시작 시각. KST 문자열."),
    ("pass_line", "A 통과 기준 점수", "bson:int", None, "N", "N", "pick-stocks A 기준 통과선. 현재 75점."),
    ("hard_exclusion_applied", "하드 제외 적용 여부", "bson:bool", None, "N", "N",
     "pick-stocks 2-2 하드 제외 적용 여부. 자료 미확보로 현재 false."),
    ("selection_status", "선정 상태 문구", "bson:string", 99, "N", "N",
     "결과 성격을 오해하지 않도록 남기는 문구. 현재 '조건부 통과(하드 제외 미확인)'."),
    ("picks", "A 기준 판정 목록", "bson:any", None, "N", "N",
     "종목별 총점·판정(조건부 통과/점수 미달/근거 부족/건수 초과)·이유·월 배분 상한."),
    ("holdings", "보유 종목 점검 결과", "bson:any", None, "N", "N",
     "holdings.json 기준 종목별 손익률·계좌 비중·경고. 미국 종목은 시세 미조회(미확인)."),
    ("krx_summary", "KRX 종가 대조 요약", "bson:any", None, "N", "N",
     "KRX 공식 Open API 종가 대조 상태별 개수(일치/차이/미발표 등)."),
    ("backtest", "주간 백테스트 요약", "bson:any", None, "Y", "N",
     "백테스트 요일에만 채운다. score_backtest_korea20_agent.main() 요약."),
    ("small_budget", "B 소액 선별 결과", "bson:any", None, "Y", "N",
     "small_budget_agent.main() 반환값(통과·관찰 종목, 8항목 점수, 하드 제외 사유, 수량 계획). 2026-12-13 추가."),
    ("report", "텔레그램 발송 본문", "bson:string", None, "N", "N", "사람이 읽는 보고서 전문. 발송 본문과 같다."),
    ("sent_message_ids", "텔레그램 message_id 목록", "bson:any", None, "Y", "N",
     "발송 성공 시에만 채운다. 중복 발송 방지 판정에 쓴다."),
    ("sent_at_kst", "발송 완료 시각(KST)", "bson:string", 32, "Y", "N", "발송 성공 시에만 채운다."),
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
     "생성 시 항상 넣는다. stock_orchestrator_agent 의 PROGRAM_ID(STOCK_ORCHESTRATOR_REPORT)."),
    ("updated_dt", "문서 수정 일시", "bson:date", None, "Y", "N", "실제 수정(발송 기록) 시에만 넣는다."),
    ("updated_by", "수정자", "bson:string", 99, "Y", "N", "실제 수정 시에만 넣는다."),
    ("deleted_dt", "논리 삭제 일시", "bson:date", None, "Y", "N", "실제 논리 삭제 시에만 넣는다."),
    ("deleted_by", "삭제자", "bson:string", 99, "Y", "N", "실제 논리 삭제 시에만 넣는다."),
]


def configure() -> None:
    """원본 등록 모듈의 전역 상수를 오케스트레이터 컬렉션 값으로 바꾼다.

    원본 함수들은 호출 시점에 이 전역 값을 읽으므로 각 노드가 호출 직전에 부른다(멱등).
    """
    base.COLLECTION_NAME = COLLECTION_NAME
    base.OBJECT_CODE = OBJECT_CODE
    base.OBJECT_NAME = OBJECT_NAME
    base.OBJECT_DESCRIPTION = OBJECT_DESCRIPTION
    base.PROGRAM_ID = PROGRAM_ID
    base.ATTRIBUTES = ATTRIBUTES


# ---------------------------------------------------------------------------
# LangGraph 노드 — 모두 configure() 후 원본 등록 함수를 호출한다(로직 복제 금지)
# ---------------------------------------------------------------------------
AgentState = base.AgentState   # 상태 키는 원본과 같다(started_at·preview·plan·identifiers 등)


# Repository·COMMENT·Class Object·중복 여부를 조회한다.
def inspect_node(state: AgentState) -> dict:
    """COMMENT 문서화 검증과 등록 계획을 만든다(원본 inspect_node)."""
    configure()
    return base.inspect_node(state)


def route_after_inspect(state: AgentState) -> str:
    """분기 한 곳: preview 면 'preview', 이미 등록이면 'sync', 처음이면 'register'(원본 규칙)."""
    configure()
    return base.route_after_inspect(state)


# --preview: 조회 결과만 출력하고 아무것도 쓰지 않는다.
def preview_node(state: AgentState) -> dict:
    """등록 계획만 출력한다(원본 preview_node)."""
    configure()
    return base.preview_node(state)


# 이미 등록돼 있으면 Object 를 다시 만들지 않고 Attribute 만 ATTRIBUTES 와 맞춘다.
def sync_node(state: AgentState) -> dict:
    """Attribute 동기화(원본 sync_node)."""
    configure()
    return base.sync_node(state)


# entity_id 발급 선언을 보정한다(원본 규칙).
def fix_entity_node(state: AgentState) -> dict:
    """entity_id 발급 선언 보정(원본 fix_entity_node)."""
    configure()
    return base.fix_entity_node(state)


# IdentifierCoordinator 로 object_id·entity_id·attribute_id 등 ID 를 발급한다.
def issue_node(state: AgentState) -> dict:
    """ID 발급(원본 issue_node)."""
    configure()
    return base.issue_node(state)


# sp_object·sp_entity·sp_attribute·sp_object_lifecycle·sp_execution_history 에 행을 넣는다.
def insert_node(state: AgentState) -> dict:
    """Repository 행 등록(원본 insert_node)."""
    configure()
    return base.insert_node(state)


# 저장 결과를 SELECT 로 다시 읽어 대조하고 출력한다(증빙).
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
    Repository 연결은 원본의 _close_repository() 로 반드시 닫는다.
    """
    preview = "--preview" in sys.argv[1:]
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    thread_id = f"preview-{uuid4()}" if preview else f"register-{OBJECT_CODE}"
    config_dict = {"configurable": {"thread_id": thread_id}}
    try:
        with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
            app = build_app(conn)
            inputs = {"started_at": base.now_kst().isoformat(), "preview": preview}
            # 중단된 실행이 있으면 inputs 대신 None 을 넘겨 그 지점에서 재개한다.
            app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)
    finally:
        base._close_repository()


if __name__ == "__main__":
    main()
