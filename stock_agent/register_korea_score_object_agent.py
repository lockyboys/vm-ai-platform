# =============================================================================
# File Name   : stock_agent/register_korea_score_object_agent.py
# Purpose     : MongoDB 컬렉션 Object 를 SPS Repository 에 등록하는 LangGraph 에이전트(한국 채점 보고서용)
# Author      : PARK HEAKYU
# Created     : 2026-12-07
# Description : sp_object·sp_entity·sp_attribute·sp_object_lifecycle·sp_execution_history 를 등록해
#               korea_daily_report_agent 의 3중 저장(FK fk_sp_object_execution_attempt_object)을 가능하게 한다.
#               register_stock_orchestrator_object_agent.py 가 이 모듈의 노드 함수를 재사용한다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261207 | CLAUDE | 최초 작성
# 20261208 | CLAUDE | LangGraph 에이전트로 전환, 파일명 register_korea_score_object.py → *_agent.py
# 20261213 | CLAUDE | 주석 현행화. ★ 노드 함수는 실행 시점에 전역 상수(COLLECTION_NAME·OBJECT_CODE·
#                     OBJECT_NAME·OBJECT_DESCRIPTION·PROGRAM_ID·ATTRIBUTES)를 읽어야 한다. 이 값을
#                     함수 안에 하드코딩하면 register_stock_orchestrator_object_agent 가 다른 컬렉션을 등록하지 못한다.
# =============================================================================
"""
File Story: 한국 20종목 일일 채점 보고서(MongoDB 컬렉션 stock_korea_daily_score)의
            Object 를 SPS Repository 에 등록하는 LangGraph 에이전트.

등록 순서(사용자 지침) — 그래프 노드와 1:1 로 맞췄다:
    ① inspect_repository     : Repository·table_schema/필드 COMMENT 확인
    ② issue_identifiers      : IdentifierCoordinator 로 object_id 등 ID 발급
    ③④⑤ insert_repository_rows : sp_object · sp_entity · sp_attribute ·
                               sp_object_lifecycle · sp_execution_history 등록
                               (sp_erd 는 기존 MongoDB ERD 를 재사용하므로 새로 만들지 않는다)
    그 뒤 verify_registration : 저장 결과를 SELECT 로 대조해 출력
    곁가지 fix_entity_identifier(entity_id 발급 선언 보정) · sync_attributes(이미 등록된 경우)

실행 모드:
    --preview  : 아무것도 쓰지 않는다. 필요한 Class Object 와 ERD, 중복 여부만 조회해 출력한다.
    (인자 없음): 실제 등록. 이미 등록돼 있으면 Object 를 다시 만들지 않고
                 Attribute 만 ATTRIBUTES 와 맞춘다(재실행 안전).
    ※ 실행 가드 LOCAL_ARGV_ALLOWLIST 가 --preview 만 허용하므로 모드 표기를 이렇게 둔다.

본보기:
    sp_object SP_RP_MCO_20260928_00003 (MONGODB_AGENT_LONG_TERM_MEMORY) 와
    sp_entity SP_RP_ENTITY_20260928_00001 의 실제 행을 조회해 형식을 그대로 따랐다.
    값을 지어내지 않고 Repository 에 있는 값만 쓴다.

Change History:
    - 20261207 | CLAUDE | 최초 작성.
    - 20261208 | CLAUDE | LangGraph 에이전트로 전환하고 파일 이름을
      register_korea_score_object.py → register_korea_score_object_agent.py 로 바꿈(사용자 요청).
      상태 폴더는 logs/register_korea_score_object 를 그대로 쓴다. 2026-12-07 등록 기록이
      그 안에 없고(그때는 그래프가 아니었다) 폴더를 옮길 이유가 없기 때문이다.
      이미 저장된 OBJECT_CODE·PROGRAM_ID 는 바꾸지 않는다. 바꾸면 등록 증빙과 대조가 끊긴다.
"""

import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.database import CommonDatabase  # noqa: E402
from engine.identifier import IdentifierCoordinator  # noqa: E402
from engine.common.repository_schema_guard import assert_schema_documented  # noqa: E402

# ---------------------------------------------------------------------------
# 등록 대상 정의
# ---------------------------------------------------------------------------
# MongoDB 컬렉션 이름. korea_daily_report_agent.py 의 COLLECTION 과 반드시 같아야 한다.
COLLECTION_NAME = "stock_korea_daily_score"
# sp_object.object_code. 기존 MONGODB_AGENT_LONG_TERM_MEMORY 와 같은 작명 규칙을 따른다.
OBJECT_CODE = "MONGODB_STOCK_KOREA_DAILY_SCORE"
OBJECT_NAME = f"MongoDB.{COLLECTION_NAME}"
OBJECT_DESCRIPTION = (
    "한국 20종목의 DART·KIS 1차 자료 기반 100점 채점 결과를 담는 MongoDB Collection Object. "
    "하드 제외(pick-stocks 2-2) 미적용 상태이므로 70점 이상은 '점수 상위 후보'이며 선정이 아니다."
)
# 이 등록 작업을 수행한 프로그램. 감사 컬럼에 그대로 남는다.
PROGRAM_ID = "REGISTER_STOCK_KOREA_DAILY_SCORE"
ACTOR = "Luckyboys"
CLIENT_IP = "127.0.0.1"

# 3중 저장에 필요한 Class Object 들. sp_object_probe.py 실행으로 존재를 이미 확인했다.
#   MDB = MongoDB Database(Level 2), MCO = MongoDB Collection Object(Level 3 클래스),
#   MCM = MongoDB Collection Master(Level 3, 문서 ID 발급), EXECUTION_HISTORY = 실행이력 ID 발급
REQUIRED_CLASS_CODES = ("MDB", "MCO", "MCM", "EXECUTION_HISTORY")

# 등록 과정에서 ID 를 발급받아야 하는 대상 필드. 어떤 Class Object 가 담당하는지는
# sp_object.target_identifier_field 로 Repository 에서 찾는다(하드코딩 금지).
IDENTIFIER_TARGET_FIELDS = ("mongodb_collection_id", "entity_id", "attribute_id",
                            "object_lifecycle_id", "execution_history_id")

# 등록할 Attribute(= MongoDB BSON 필드) 정의.
# korea_daily_report_agent.py 가 실제로 저장하는 키와 1:1 로 맞춘다.
# (이름, 한글명, bson 타입, 길이, nullable, PK, 설명)
ATTRIBUTES = [
    ("_id", "실행 시도 식별자", "bson:string", 99, "N", "Y",
     "문서 식별자. sp_execution_history.execution_history_id 와 같은 값이며 "
     "sp_object_execution_link.object_attempt_id 와도 같다. 실행 1회당 문서 1건이므로 "
     "MariaMongoWriteService 의 insert 와 보상 삭제가 정확히 1건을 가리킨다."),
    ("run_date", "실행 기준일", "bson:string", 10, "N", "N",
     "실행일 YYYY-MM-DD. 같은 날 중복 발송을 막는 조회 키다. "
     "_id 가 실행 시도 ID 로 바뀌면서 날짜 조회용으로 따로 둔다."),
    ("run_at_kst", "채점 실행 시각(KST)", "bson:string", 32, "N", "N",
     "채점을 시작한 시각. KST 문자열."),
    ("pass_line", "통과 기준 점수", "bson:int", None, "N", "N",
     "이 실행에서 적용한 통과선. 현재 70점."),
    ("scored", "채점 종목 수", "bson:int", None, "N", "N",
     "실제로 채점에 성공한 종목 수."),
    ("score70_only", "통과선 이상 종목 수", "bson:int", None, "N", "N",
     "총점만 통과선을 넘은 종목 수. 하드 제외를 통과했다는 뜻이 아니다."),
    ("hard_exclusion_applied", "하드 제외 적용 여부", "bson:bool", None, "N", "N",
     "pick-stocks 스킬 2-2 하드 제외 적용 여부. 현재 false(미적용)."),
    ("selection_status", "선정 상태 문구", "bson:string", 99, "N", "N",
     "결과의 성격을 오해하지 않도록 남기는 문구. 현재 '점수 상위 후보(선정 아님)'."),
    ("value_pool", "가치 지표 비교 모집단", "bson:string", 150, "N", "N",
     "가치 20점의 중앙값을 계산한 모집단 설명. 현재 KODEX200 상위 30종목."),
    ("report", "텔레그램 발송 본문", "bson:string", None, "N", "N",
     "사람이 읽는 보고서 전문. 발송 본문과 같다."),
    ("results", "종목별 채점 결과", "bson:any", None, "N", "N",
     "종목별 총점·점수 배열·항목별 근거(지표·실측값·구간·점수·만점·출처)."),
    ("sent_message_ids", "텔레그램 message_id 목록", "bson:any", None, "Y", "N",
     "발송 성공 시에만 채운다. 중복 발송 방지 판정에 쓴다."),
    ("sent_at_kst", "발송 완료 시각(KST)", "bson:string", 32, "Y", "N",
     "발송 성공 시에만 채운다."),
    # --- 선정 근거 누적과 사후 검증 (2026-12-14 추가) -----------------------
    # Google Research harness2 의 EXPERIENCE 양식에서 가져온 칸들이다.
    # evidence(왜 믿는지)는 results 안에 항목별 출처까지 이미 있으므로 추가하지 않는다.
    # 빠져 있던 것은 "다음에 언제 꺼내 쓸지"와 "맞았는지 어떻게 확인할지" 두 가지뿐이다.
    # 모두 nullable: 현재 채점 에이전트는 이 값을 만들지 않으며, 사람 또는 AI 가 선정 시
    # cue·lesson·confidence 를, 사후에 verdict·observed 를 채운다.
    ("cue_text", "cue 언제 꺼내 쓸지", "bson:string", 500, "Y", "N",
     "이 채점 결과를 다음에 어떤 장세에서 찾아 쓸지 적는 검색 키. "
     "예: 환율 1450원 상향 돌파 + 거래대금 급감. harness2 INDEX.md 의 cue 와 같은 역할."),
    ("lesson_text", "lesson 무엇을 할지", "bson:string", 500, "Y", "N",
     "그 장세에서 취할 조치. 예: 추세추종 점수에서 수출주 가중 하향."),
    ("confidence_code", "confidence 어디까지 믿을지", "bson:string", 20, "Y", "N",
     "HIGH, MEDIUM, LOW 중 하나. 사후 관측이 쌓이면 상향·하향한다. "
     "pass_line 이나 총점과 다르다. 점수는 종목 평가이고 이 값은 판단 자체의 신뢰 수준이다."),
    ("verdict_json", "사후 판정과 그 근거", "bson:any", None, "Y", "N",
     "채점이 실제로 유효했는지를 20거래일·60거래일 두 시점에서 판정하고 그 근거를 함께 담는다. "
     "판정 규칙(2026-12-14 확정): 대상은 그날 pass_line 이상 후보군의 평균 수익률, "
     "벤치마크는 같은 기간 KODEX200 수익률, 초과수익률 +3%p 이상이면 HELPED, "
     "-3%p 이하면 HURT, 그 사이는 NEUTRAL(잡음 구간)이다. "
     "구조: {rule: {benchmark, threshold_pp, target, pass_line}, "
     "d20: {observed_dt, cohort_return_pct, benchmark_return_pct, excess_pp, verdict, cohort}, "
     "d60: {같은 형식}}. "
     "판정값만 두지 않고 후보군 수익률·벤치마크·초과분·대상 종목코드를 함께 남긴다. "
     "근거 없는 판정은 신뢰하지 않는다는 운영 원칙에 따른 것이다. "
     "채점 시점에는 비어 있고 별도 관측 에이전트가 해당 거래일이 지난 뒤 채운다. "
     "이 필드가 생기기 전에는 70점 통과 종목이 실제로 올랐는지 집계할 수단이 전혀 없었다. "
     "표본 1건으로는 점수 체계의 타당성을 증명할 수 없으며 최소 30건 이상 누적이 필요하다. "
     "20거래일 수익률은 시장 전체 변동과 업종 쏠림에 크게 좌우된다는 한계가 있다."),
    # --- sp_object_execution_link 와 대조하기 위한 키 3개 (사용자 지침) ---
    ("mongodb_database_id", "MongoDB Database Object ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_database_id 와 같은 값. MDB Object 의 object_id."),
    ("mongodb_collection_id", "MongoDB Collection Object ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_collection_id 와 같은 값. 이 컬렉션 Object 의 object_id."),
    ("mongodb_document_master_id", "MongoDB 문서 Master ID", "bson:string", 99, "N", "N",
     "sp_object_execution_link.mongodb_document_master_id 와 같은 값. "
     "reserve_document_master_id 로 발급한 Level 4 ID 이며 MCM 클래스 ID 를 재사용하지 않는다."),
    # --- 감사 필드. 생성 시에만 넣고, 수정·삭제 필드는 실제 발생 시에만 넣는다(사용자 지침) ---
    ("created_dt", "문서 생성 일시", "bson:date", None, "N", "N",
     "문서를 처음 저장한 시각. 생성 시 항상 넣는다."),
    ("created_by", "생성자", "bson:string", 99, "N", "N",
     "생성 시 항상 넣는다."),
    ("client_ip", "클라이언트 IP", "bson:string", 45, "N", "N",
     "생성 시 항상 넣는다."),
    ("program_id", "실행 프로그램", "bson:string", 150, "N", "N",
     "생성 시 항상 넣는다. korea_daily_report_agent 의 PROGRAM_ID."),
    ("updated_dt", "문서 수정 일시", "bson:date", None, "Y", "N",
     "실제 수정이 일어난 경우에만 넣는다. 의미 없는 null 을 만들지 않는다."),
    ("updated_by", "수정자", "bson:string", 99, "Y", "N",
     "실제 수정이 일어난 경우에만 넣는다."),
    ("deleted_dt", "논리 삭제 일시", "bson:date", None, "Y", "N",
     "실제 논리 삭제 처리 시에만 넣는다."),
    ("deleted_by", "삭제자", "bson:string", 99, "Y", "N",
     "실제 논리 삭제 처리 시에만 넣는다."),
]

# 등록·실행 저장이 손대는 테이블. COMMENT 문서화 여부를 먼저 검증한다(지침 ①).
GUARDED_TABLES = ("sp_object", "sp_entity", "sp_attribute", "sp_erd",
                  "sp_object_lifecycle", "sp_execution_history",
                  "sp_object_execution_link")


def now_kst() -> datetime:
    """감사 컬럼에 쓸 KST 현재 시각. 로그·저장 타임스탬프는 KST 를 쓴다."""
    return datetime.now(ZoneInfo("Asia/Seoul"))


def load_class_objects(repository: CommonDatabase) -> dict:
    """ID 발급과 FK 에 필요한 Class Object 들을 Repository 에서 읽는다.

    두 가지를 읽는다.
      1) REQUIRED_CLASS_CODES: object_code 로 직접 찾는다.
      2) IDENTIFIER_TARGET_FIELDS: 어떤 Object 가 그 필드의 ID 를 발급하는지
         target_identifier_field 로 찾는다. Object Code 를 하드코딩하지 않기 위함이다.
    """
    code_placeholders = ", ".join(["%s"] * len(REQUIRED_CLASS_CODES))
    by_code = repository.fetch_all(
        f"""SELECT object_id, object_code, object_name, object_level,
                   identifier_target_code, target_identifier_field,
                   sequence_scope_code, sequence_length, business_code, domain_code
            FROM sp_object
            WHERE object_code IN ({code_placeholders})
              AND active_yn = 'Y' AND status_code = 'ACTIVE' AND deleted_dt IS NULL""",
        tuple(REQUIRED_CLASS_CODES),
    )

    field_placeholders = ", ".join(["%s"] * len(IDENTIFIER_TARGET_FIELDS))
    by_field = repository.fetch_all(
        f"""SELECT object_id, object_code, object_name, object_level,
                   identifier_target_code, target_identifier_field,
                   sequence_scope_code, sequence_length, business_code, domain_code
            FROM sp_object
            WHERE target_identifier_field IN ({field_placeholders})
              AND active_yn = 'Y' AND status_code = 'ACTIVE' AND deleted_dt IS NULL
            ORDER BY target_identifier_field, object_level""",
        tuple(IDENTIFIER_TARGET_FIELDS),
    )
    return {"by_code": by_code, "by_field": by_field}


def existing_registration(repository: CommonDatabase) -> list:
    """이미 등록돼 있는지 확인한다. 있으면 다시 만들지 않는다."""
    return repository.fetch_all(
        """SELECT object_id, object_code, object_name, object_level, status_code
           FROM sp_object
           WHERE object_code = %s AND deleted_dt IS NULL""",
        (OBJECT_CODE,),
    )


def mongo_erd_candidates(repository: CommonDatabase) -> list:
    """MongoDB Entity 가 실제로 쓰고 있는 ERD 를 찾는다.

    새 ERD 를 만들지 않고 기존 MongoDB Entity 와 같은 ERD 를 재사용하는 것이
    Repository First 에 맞다. 어떤 ERD 인지는 조회로 확인한다.
    """
    return repository.fetch_all(
        """SELECT e.erd_id, COUNT(*) AS entity_count
           FROM sp_entity e
           WHERE e.mongodb_collection_id IS NOT NULL AND e.deleted_dt IS NULL
           GROUP BY e.erd_id""",
    )


def entity_table_objects(repository: CommonDatabase) -> list:
    """sp_entity 의 entity_id 를 발급하는 Object 를 찾는다.

    IDENTIFIER_TARGET_FIELDS 조회에서 entity_id 담당 Object 가 나오지 않았다(2026-12-07 preview).
    sp_attribute·sp_object_lifecycle 는 te_story_platform.<테이블명> Object 가 담당했으므로
    sp_entity 도 같은 작명의 Object 가 있는지, target_identifier_field 가 무엇인지 사실만 확인한다.
    """
    return repository.fetch_all(
        """SELECT object_id, object_code, object_name, object_level,
                  identifier_target_code, target_identifier_field,
                  sequence_scope_code, sequence_length, active_yn, status_code,
                  business_code, domain_code
           FROM sp_object
           WHERE object_name LIKE %s AND deleted_dt IS NULL""",
        ("%sp_entity%",),
    )


def column_max_length(repository: CommonDatabase, table_name: str, column_name: str) -> int:
    """Identifier 길이 상한을 information_schema 에서 읽는다.

    IdentifierCoordinator.resolve 는 maximum_length 를 요구한다. 상한을 코드에 적지 않고
    실제 컬럼 정의에서 읽어야 스키마가 바뀌어도 어긋나지 않는다.
    """
    row = repository.fetch_one(
        """SELECT character_maximum_length FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s AND column_name = %s""",
        (repository.database_name, table_name, column_name),
    )
    if not row or not row.get("character_maximum_length"):
        raise RuntimeError(f"컬럼 메타데이터 없음: {table_name}.{column_name}")
    return int(row["character_maximum_length"])


def issue_identifier(repository: CommonDatabase, class_metadata: dict,
                     table_name: str, column_name: str) -> str:
    """IdentifierCoordinator 로 ID 1건을 발급한다(지침 ②).

    FastAPI/LangGraph/agent_memory.py 의 _next_execution_id 와 같은 절차다.
    Sequence 소비는 자체 트랜잭션으로 commit 한다. 이후 INSERT 가 실패해도
    소비된 Sequence 는 재사용하지 않는다(common/database.py 의 주석과 같은 정책).
    """
    coordinator = IdentifierCoordinator(repository)
    request, prepared = coordinator.prepare_registered_object(
        object_metadata=class_metadata,
        created_by=ACTOR, updated_by=ACTOR,
        client_ip=CLIENT_IP, program_id=PROGRAM_ID,
    )
    maximum_length = column_max_length(repository, table_name, column_name)
    coordinator.acquire(prepared)
    try:
        repository.begin()
        try:
            identifier = coordinator.resolve(
                request=request, prepared=prepared, maximum_length=maximum_length,
            ).identifier
            repository.commit()
            return identifier
        except Exception:
            repository.rollback()
            raise
    finally:
        coordinator.release(prepared)


def pick_one(rows: list, key: str, value: str) -> dict:
    """조회 결과에서 조건에 맞는 행이 정확히 1건인지 확인하고 돌려준다.

    0건이거나 2건 이상이면 멈춘다. 여러 후보 중 하나를 임의로 고르면
    값을 지어내는 것과 같기 때문이다.
    """
    matched = [row for row in rows if row.get(key) == value]
    if len(matched) != 1:
        raise RuntimeError(f"{key}={value} 인 행이 1건이 아니다: {len(matched)}건")
    return matched[0]


def fix_entity_identifier_target(repository: CommonDatabase, entity_object: dict) -> dict:
    """sp_entity 의 entity_id 발급 선언 누락을 보정한다(2026-12-07 LuckyBoys 승인, A안).

    확인한 사실:
        - TE_STORY_PLATFORM_SP_ENTITY(SP_RP_TABLE_20260803_00021)는 존재하나
          target_identifier_field 가 NULL 이어서 entity_id 를 발급할 주체가 없었다.
        - 같은 성격의 TE_STORY_PLATFORM_SP_ATTRIBUTE 는 'attribute_id',
          TE_STORY_PLATFORM_SP_OBJECT_LIFECYCLE 는 'object_lifecycle_id' 로 채워져 있다.
    따라서 누락 보정이며 새 규칙을 만드는 것이 아니다.
    이미 값이 있으면 건드리지 않는다(재실행 안전).
    """
    before = repository.fetch_one(
        "SELECT object_id, object_code, target_identifier_field, updated_by, updated_dt "
        "FROM sp_object WHERE object_id = %s",
        (entity_object["object_id"],),
    )
    if before and before.get("target_identifier_field") == "entity_id":
        return {"action": "SKIPPED_ALREADY_SET", "before": before, "after": before}

    repository.begin()
    try:
        affected = repository.execute(
            """UPDATE sp_object
               SET target_identifier_field = %s, updated_by = %s, updated_dt = %s
               WHERE object_id = %s AND target_identifier_field IS NULL""",
            ("entity_id", ACTOR, now_kst().replace(tzinfo=None), entity_object["object_id"]),
        )
        if affected != 1:
            raise RuntimeError(f"보정 대상이 1행이 아니다: {affected}행")
        repository.commit()
    except Exception:
        repository.rollback()
        raise

    after = repository.fetch_one(
        "SELECT object_id, object_code, target_identifier_field, updated_by, updated_dt "
        "FROM sp_object WHERE object_id = %s",
        (entity_object["object_id"],),
    )
    return {"action": "UPDATED", "before": before, "after": after}


def sync_attributes(repository: CommonDatabase, collection_object: dict,
                    attribute_owner: dict) -> dict:
    """이미 등록된 Object 의 Attribute 를 ATTRIBUTES 와 맞춘다.

    왜 필요한가:
        문서 구조가 바뀌면(예: _id 의 의미 변경, run_date 추가) Repository 의
        sp_attribute 가 실제 문서와 어긋난다. 어긋난 채로 두면 Repository 가
        단일 원천이 아니게 되므로, 빠진 Attribute 는 추가하고 설명이 달라진
        Attribute 는 주석을 고친다.
    하지 않는 일:
        ATTRIBUTES 에 없는 기존 Attribute 를 지우지 않는다. 삭제는 사용자가
        따로 지시할 때만 한다(원본 보존).
    """
    entity = repository.fetch_one(
        "SELECT entity_id FROM sp_entity WHERE object_id = %s AND deleted_dt IS NULL",
        (collection_object["object_id"],),
    )
    if not entity:
        raise RuntimeError(f"Entity 없음: {collection_object['object_id']}")
    entity_id = entity["entity_id"]

    current = repository.fetch_all(
        """SELECT attribute_id, attribute_name, attribute_name_ko, data_type,
                  length_no, nullable_yn, primary_key_yn, attribute_comment, sort_no
           FROM sp_attribute
           WHERE entity_id = %s AND deleted_dt IS NULL""",
        (entity_id,),
    )
    by_name = {row["attribute_name"]: row for row in current}

    added, updated = [], []
    now_value = now_kst().replace(tzinfo=None)
    repository.begin()
    try:
        for sort_no, (name, name_ko, data_type, length_no, nullable_yn,
                      primary_key_yn, comment) in enumerate(ATTRIBUTES, start=1):
            existing = by_name.get(name)
            if existing is None:
                # 빠진 Attribute 추가. ID 는 Identifier 엔진으로 발급한다.
                attribute_id = issue_identifier(
                    repository, attribute_owner, "sp_attribute", "attribute_id")
                # issue_identifier 가 자체 commit 하므로 트랜잭션을 다시 연다.
                repository.begin()
                repository.execute(
                    """INSERT INTO sp_attribute
                       (attribute_id, object_id, entity_id, attribute_name, attribute_name_ko,
                        attribute_name_en, column_name, data_type, length_no, nullable_yn,
                        primary_key_yn, unique_yn, attribute_comment, sort_no,
                        created_by, created_dt, client_ip, program_id, mongodb_field_path)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                               %s, %s, %s, %s, %s)""",
                    (attribute_id, collection_object["object_id"], entity_id,
                     name, name_ko, name, name, data_type, length_no, nullable_yn,
                     primary_key_yn, primary_key_yn, comment, sort_no,
                     ACTOR, now_value, CLIENT_IP, PROGRAM_ID, name),
                )
                added.append({"attribute_id": attribute_id, "attribute_name": name})
                continue

            # 설명·타입·정렬이 달라진 경우에만 고친다. 같으면 건드리지 않아 updated_* 가 안 생긴다.
            if (existing["attribute_comment"] != comment
                    or existing["attribute_name_ko"] != name_ko
                    or existing["data_type"] != data_type
                    or existing["sort_no"] != sort_no):
                repository.execute(
                    """UPDATE sp_attribute
                       SET attribute_name_ko = %s, data_type = %s, length_no = %s,
                           nullable_yn = %s, primary_key_yn = %s, unique_yn = %s,
                           attribute_comment = %s, sort_no = %s,
                           updated_by = %s, updated_dt = %s
                       WHERE attribute_id = %s""",
                    (name_ko, data_type, length_no, nullable_yn, primary_key_yn,
                     primary_key_yn, comment, sort_no, ACTOR, now_value,
                     existing["attribute_id"]),
                )
                updated.append({"attribute_id": existing["attribute_id"],
                                "attribute_name": name})
        repository.commit()
    except Exception:
        repository.rollback()
        raise

    total = repository.fetch_one(
        "SELECT COUNT(*) AS cnt FROM sp_attribute WHERE entity_id = %s AND deleted_dt IS NULL",
        (entity_id,),
    )
    return {"entity_id": entity_id, "added": added, "updated": updated,
            "attribute_total": total}


def insert_registration(repository: CommonDatabase, identifiers: dict,
                        erd_id: str, mdb_object: dict, mco_class: dict) -> None:
    """sp_object → lifecycle → sp_entity → sp_attribute → sp_execution_history 를
    한 트랜잭션으로 등록한다(지침 ③④⑤).

    순서 이유:
        sp_object_lifecycle.object_id 가 sp_object 를 참조하므로 sp_object 를 먼저 넣고,
        sp_object.lifecycle_id 는 lifecycle 행이 생긴 뒤에 UPDATE 로 연결한다.
    sp_erd 는 새로 만들지 않고 기존 MongoDB Entity 가 쓰는 ERD 를 재사용한다.
    """
    created_dt = now_kst().replace(tzinfo=None)
    repository.begin()
    try:
        # ③-1 sp_object. lifecycle_id 는 아직 없으므로 NULL 로 넣고 뒤에서 연결한다.
        repository.execute(
            """INSERT INTO sp_object
               (object_id, object_code, object_name, business_code, domain_code,
                object_type_code, object_description, parent_object_id, object_level,
                sort_no, status_code, active_yn, created_by, created_dt,
                client_ip, program_id, target_identifier_field,
                sequence_scope_code, sequence_length, identifier_target_code)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                       %s, %s, %s, %s, %s, %s)""",
            (identifiers["object_id"], OBJECT_CODE, OBJECT_NAME,
             mco_class["business_code"], mco_class["domain_code"],
             "REPOSITORY", OBJECT_DESCRIPTION, mdb_object["object_id"], 2,
             0, "ACTIVE", "Y", ACTOR, created_dt,
             CLIENT_IP, PROGRAM_ID, "mongodb_collection_id",
             mco_class["sequence_scope_code"], mco_class["sequence_length"], "MCO"),
        )

        # ④ sp_object_lifecycle. 실제로 확인한 사실만 적는다.
        repository.execute(
            """INSERT INTO sp_object_lifecycle
               (object_lifecycle_id, object_id, lifecycle_status_code, lifecycle_event_code,
                lifecycle_reason, lifecycle_note, effective_start_dt,
                created_by, created_dt, client_ip, program_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (identifiers["object_lifecycle_id"], identifiers["object_id"],
             "REGISTERED", "REGISTER",
             "한국 20종목 일일 채점 보고서의 MongoDB Collection Object 등록",
             "INSERT 와 SELECT 로 확인함. 하드 제외(pick-stocks 2-2)는 미적용 상태이며 "
             "다른 단계를 완료로 표시하지 않는다.",
             created_dt, ACTOR, created_dt, CLIENT_IP, PROGRAM_ID),
        )

        # ③-2 sp_object.lifecycle_id 연결. 실제 수정이므로 updated_* 를 채운다.
        repository.execute(
            """UPDATE sp_object SET lifecycle_id = %s, updated_by = %s, updated_dt = %s
               WHERE object_id = %s""",
            (identifiers["object_lifecycle_id"], ACTOR, created_dt, identifiers["object_id"]),
        )

        # ③-3 sp_entity. mongodb_collection_id 를 채워야 Mongo Collection 계약이 된다
        #      (sp_entity 테이블 COMMENT 의 ENGINE_GUIDE).
        repository.execute(
            """INSERT INTO sp_entity
               (entity_id, erd_id, object_id, entity_name, business_code, domain_code,
                entity_comment, entity_type_code, enabled_yn, sort_no,
                created_by, created_dt, client_ip, program_id, mongodb_collection_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (identifiers["entity_id"], erd_id, identifiers["object_id"], COLLECTION_NAME,
             mco_class["business_code"], mco_class["domain_code"],
             "한국 20종목의 DART·KIS 기반 100점 채점 결과 문서.",
             "MASTER", "Y", 0,
             ACTOR, created_dt, CLIENT_IP, PROGRAM_ID, identifiers["object_id"]),
        )

        # ③-4 sp_attribute. MongoDB 필드이므로 data_type 은 bson: 접두사를 쓴다.
        for sort_no, (name, name_ko, data_type, length_no, nullable_yn,
                      primary_key_yn, comment) in enumerate(ATTRIBUTES, start=1):
            repository.execute(
                """INSERT INTO sp_attribute
                   (attribute_id, object_id, entity_id, attribute_name, attribute_name_ko,
                    attribute_name_en, column_name, data_type, length_no, nullable_yn,
                    primary_key_yn, unique_yn, attribute_comment, sort_no,
                    created_by, created_dt, client_ip, program_id, mongodb_field_path)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                           %s, %s, %s, %s, %s)""",
                (identifiers["attribute_ids"][sort_no - 1], identifiers["object_id"],
                 identifiers["entity_id"], name, name_ko, name, name, data_type,
                 length_no, nullable_yn, primary_key_yn, primary_key_yn,
                 comment, sort_no, ACTOR, created_dt, CLIENT_IP, PROGRAM_ID, name),
            )

        # ⑤ sp_execution_history 기본 등록. 등록 작업 자체의 실행 이력이다.
        repository.execute(
            """INSERT INTO sp_execution_history
               (execution_history_id, trace_id, engine_code, object_code, object_id,
                generated_identifier, repository_status_code, mongodb_status_code,
                execution_status_code, history_status_code,
                created_by, program_id, client_ip)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (identifiers["execution_history_id"], identifiers["execution_history_id"],
             "OBJECT_RUNTIME", OBJECT_CODE, identifiers["object_id"],
             identifiers["object_id"], "SUCCESS", "READY", "SUCCESS", "SAVED",
             ACTOR, PROGRAM_ID, CLIENT_IP),
        )
        repository.commit()
    except Exception:
        repository.rollback()
        raise


# ---------------------------------------------------------------------------
# LangGraph 에이전트 (2026-12-08 사용자 요청)
# ---------------------------------------------------------------------------
# 왜 그래프로 바꾸나:
#   등록은 ① COMMENT 확인 → ② ID 발급 → ③④⑤ INSERT 로 단계가 분명하고,
#   ②에서 소비한 Sequence 는 되돌릴 수 없다. 단계를 노드로 나누고 체크포인트를 두면
#   ③에서 실패한 뒤 같은 thread_id 로 다시 불렀을 때 ②를 또 돌지 않고
#   이미 발급한 ID 로 이어서 INSERT 한다. Sequence 를 두 번 태우지 않기 위한 구조다.
#   stock_agent/global_stock_agent.py 의 그래프 규약을 그대로 따른다.
class AgentState(TypedDict, total=False):
    started_at: str        # 실행 시작 시각(ISO)
    preview: bool          # True 면 조회만 하고 아무것도 쓰지 않는다
    plan: dict             # ① 조회 결과(Class Object·ERD·중복 여부)
    already: list          # 이미 등록된 sp_object 행. 있으면 Attribute 만 맞춘다
    erd_id: str            # 재사용한 ERD ID
    entity_fix: dict       # entity_id 발급 선언 누락 보정 결과(A안)
    identifiers: dict      # ② 발급한 ID 모음
    attribute_sync: dict   # 이미 등록된 경우의 Attribute 동기화 결과
    verification: dict     # 저장 후 SELECT 대조 결과


# 프로세스 안에서 공유하는 Repository 연결. 노드마다 새로 열지 않는다.
_REPOSITORY = None


def _repository() -> CommonDatabase:
    """Repository 연결을 한 프로세스에서 하나만 만들어 돌려준다.

    CommonDatabase 는 직렬화가 안 되므로 그래프 상태에 담을 수 없다.
    노드마다 새로 열면 커넥션이 쌓이고 트랜잭션 경계가 흐려지므로 하나를 공유한다.
    """
    global _REPOSITORY
    if _REPOSITORY is None:
        _REPOSITORY = CommonDatabase(database_role="STORY", connect_mongodb=False)
    return _REPOSITORY


def _close_repository() -> None:
    """main() 이 끝날 때 연결을 닫는다."""
    global _REPOSITORY
    if _REPOSITORY is not None:
        _REPOSITORY.close()
        _REPOSITORY = None


# ① Repository·COMMENT 확인과 Class Object·ERD·중복 조회. 아무것도 쓰지 않는다.
def inspect_node(state: AgentState) -> dict:
    """COMMENT 문서화를 검증하고 등록에 필요한 사실만 모은다."""
    repository = _repository()
    # 문서화가 빠진 테이블이 있으면 여기서 멈춘다.
    assert_schema_documented(repository, repository.database_name, GUARDED_TABLES)

    classes = load_class_objects(repository)
    already = existing_registration(repository)
    erds = mongo_erd_candidates(repository)
    plan = {
        "mode": "preview" if state["preview"] else "apply",
        "database_name": repository.database_name,
        "schema_documented": True,
        "target": {
            "collection_name": COLLECTION_NAME,
            "object_code": OBJECT_CODE,
            "object_name": OBJECT_NAME,
            "attribute_count": len(ATTRIBUTES),
        },
        "already_registered": already,
        "class_objects_by_code": classes["by_code"],
        "identifier_owners_by_target_field": classes["by_field"],
        "mongo_erd_candidates": erds,
        "entity_table_objects": entity_table_objects(repository),
    }
    return {"plan": plan, "already": already}


# preview · 이미 등록됨 · 신규 등록 세 갈래로 나눈다.
def route_after_inspect(state: AgentState) -> str:
    """preview 면 조회만, 이미 등록돼 있으면 Attribute 동기화, 아니면 신규 등록."""
    if state["preview"]:
        return "preview"
    return "sync" if state["already"] else "register"


# preview: 조회 결과만 출력한다.
def preview_node(state: AgentState) -> dict:
    """사실만 출력한다. 쓰기 작업이 없다."""
    print(json.dumps({**state["plan"], "action": "PREVIEW_ONLY"},
                     ensure_ascii=False, indent=2, default=str))
    return {}


# 이미 등록된 경우: Object 는 다시 만들지 않고 Attribute 만 ATTRIBUTES 와 맞춘다.
def sync_node(state: AgentState) -> dict:
    """문서 구조가 바뀌었을 수 있으므로 빠진 Attribute 를 넣고 주석을 고친다."""
    repository = _repository()
    classes = load_class_objects(repository)
    attribute_owner = pick_one(classes["by_field"], "object_code",
                               "TE_STORY_PLATFORM_SP_ATTRIBUTE")
    synced = sync_attributes(repository, state["already"][0], attribute_owner)
    print(json.dumps({**state["plan"],
                      "action": "ALREADY_REGISTERED_ATTRIBUTES_SYNCED",
                      "attribute_sync": synced},
                     ensure_ascii=False, indent=2, default=str))
    return {"attribute_sync": synced}


# A안: entity_id 발급 선언 누락 보정. ID 발급보다 먼저 끝나야 한다.
def fix_entity_node(state: AgentState) -> dict:
    """sp_entity 의 target_identifier_field 가 비어 있으면 'entity_id' 로 채운다."""
    repository = _repository()
    entity_objects = entity_table_objects(repository)
    if len(entity_objects) != 1:
        raise RuntimeError(f"sp_entity Object 후보가 1건이 아니다: {len(entity_objects)}건")
    return {"entity_fix": fix_entity_identifier_target(repository, entity_objects[0])}


# ② 필요한 ID 를 모두 발급한다. 발급은 각각 자체 트랜잭션으로 commit 된다.
def issue_node(state: AgentState) -> dict:
    """object_id·entity_id·lifecycle·execution_history·attribute ID 를 발급한다.

    이 노드가 끝나면 발급 결과가 체크포인트에 남는다. 다음 노드(INSERT)가 실패해도
    같은 thread_id 로 다시 부르면 여기를 건너뛰어 Sequence 를 다시 소비하지 않는다.
    """
    repository = _repository()
    classes = load_class_objects(repository)
    mco_class = pick_one(classes["by_code"], "object_code", "MCO")
    history_class = pick_one(classes["by_code"], "object_code", "EXECUTION_HISTORY")
    attribute_owner = pick_one(classes["by_field"], "object_code",
                               "TE_STORY_PLATFORM_SP_ATTRIBUTE")
    lifecycle_owner = pick_one(classes["by_field"], "object_code",
                               "TE_STORY_PLATFORM_SP_OBJECT_LIFECYCLE")
    # 보정이 끝난 뒤의 값을 다시 읽어 쓴다. 코드에 적지 않는다.
    entity_owner = entity_table_objects(repository)[0]

    identifiers = {
        "object_id": issue_identifier(repository, mco_class, "sp_object", "object_id"),
        "entity_id": issue_identifier(repository, entity_owner, "sp_entity", "entity_id"),
        "object_lifecycle_id": issue_identifier(
            repository, lifecycle_owner, "sp_object_lifecycle", "object_lifecycle_id"),
        "execution_history_id": issue_identifier(
            repository, history_class, "sp_execution_history", "execution_history_id"),
        "attribute_ids": [
            issue_identifier(repository, attribute_owner, "sp_attribute", "attribute_id")
            for _ in ATTRIBUTES
        ],
    }
    return {"identifiers": identifiers}


# ③④⑤ 한 트랜잭션으로 등록한다.
def insert_node(state: AgentState) -> dict:
    """sp_object → lifecycle → sp_entity → sp_attribute → sp_execution_history 를 넣는다."""
    repository = _repository()
    classes = load_class_objects(repository)
    mco_class = pick_one(classes["by_code"], "object_code", "MCO")
    mdb_object = pick_one(classes["by_code"], "object_code", "MDB")
    erds = mongo_erd_candidates(repository)
    if len(erds) != 1:
        raise RuntimeError(f"MongoDB Entity 가 쓰는 ERD 후보가 1건이 아니다: {len(erds)}건")
    erd_id = erds[0]["erd_id"]
    insert_registration(repository, state["identifiers"], erd_id, mdb_object, mco_class)
    return {"erd_id": erd_id}


# 저장 후 SELECT 로 대조한다(증빙). 숫자를 추정하지 않고 실제로 읽는다.
def verify_node(state: AgentState) -> dict:
    """등록된 다섯 테이블을 다시 읽어 결과를 출력한다."""
    repository = _repository()
    identifiers = state["identifiers"]
    verification = {
        "sp_object": repository.fetch_all(
            "SELECT object_id, object_code, object_name, object_level, parent_object_id, "
            "lifecycle_id, status_code FROM sp_object WHERE object_id = %s",
            (identifiers["object_id"],)),
        "sp_entity": repository.fetch_all(
            "SELECT entity_id, erd_id, object_id, entity_name, mongodb_collection_id "
            "FROM sp_entity WHERE entity_id = %s", (identifiers["entity_id"],)),
        "sp_attribute_count": repository.fetch_one(
            "SELECT COUNT(*) AS cnt FROM sp_attribute WHERE entity_id = %s",
            (identifiers["entity_id"],)),
        "sp_object_lifecycle": repository.fetch_all(
            "SELECT object_lifecycle_id, object_id, lifecycle_status_code, "
            "lifecycle_event_code FROM sp_object_lifecycle WHERE object_lifecycle_id = %s",
            (identifiers["object_lifecycle_id"],)),
        "sp_execution_history": repository.fetch_all(
            "SELECT execution_history_id, object_code, object_id, execution_status_code, "
            "history_status_code FROM sp_execution_history WHERE execution_history_id = %s",
            (identifiers["execution_history_id"],)),
    }
    print(json.dumps({**state["plan"], "action": "REGISTERED",
                      "erd_id_reused": state["erd_id"],
                      "entity_identifier_fix": state["entity_fix"],
                      "identifiers": identifiers, "verification": verification},
                     ensure_ascii=False, indent=2, default=str))
    return {"verification": verification}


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

    thread_id 를 OBJECT_CODE 로 고정한다. 등록은 이 Object 하나에 대한 1회 작업이므로,
    중간에 끊겼을 때 같은 ID 로 다시 부르면 끝난 노드를 건너뛰고 이어서 돈다.
    이미 끝까지 돈 경우에는 next 가 비어 있어 처음부터 새로 돈다(그때는 Attribute 동기화로 간다).
    """
    preview = "--preview" in sys.argv[1:]
    now = now_kst()
    state_dir = PROJECT_ROOT / "logs" / "register_korea_score_object"
    state_dir.mkdir(parents=True, exist_ok=True)
    thread_id = f"preview-{uuid4()}" if preview else f"register-{OBJECT_CODE}"
    config_dict = {"configurable": {"thread_id": thread_id}}
    try:
        with closing(sqlite3.connect(state_dir / "checkpoints.sqlite",
                                     check_same_thread=False)) as conn:
            app = build_app(conn)
            inputs = {"started_at": now.isoformat(), "preview": preview}
            # 중단된 실행이 있으면 inputs 대신 None 을 넘겨 그 지점에서 재개한다.
            app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)
    finally:
        _close_repository()


if __name__ == "__main__":
    main()
