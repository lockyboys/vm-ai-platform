# =============================================================================
# File Name   : stock_agent/korea_daily_report_agent.py
# Purpose     : 한국 20종목 일일 채점 보고서 LangGraph 에이전트 — SPS 3중 저장 + 텔레그램 발송
# Author      : PARK HEAKYU
# Created     : 2026-12-07
# Description : score_korea20_agent.main() 결과로 요약문을 만들어 MariaDB sp_execution_history +
#               MongoDB stock_korea_daily_score + sp_object_execution_link 에 3중 저장한 뒤 텔레그램으로 보낸다.
#               서버 crontab 으로 매일 실행(crontab/register_korea_daily_report_agent.py 가 관리).
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261207 | CLAUDE | korea_daily_report.py 최초 작성(사용자 승인 B2안), 3중 저장·텔레그램 발송
# 20261208 | CLAUDE | LangGraph 그래프로 전환, 파일명 korea_daily_report_agent.py, crontab 07:00 등록
# 20261209 | CLAUDE | 폴더명 오타 stack_agent → stock_agent (경로·import 만 변경)
# 20261213 | CLAUDE | build_report 축약: 20종목 전체 근거(약 18,000자, 텔레그램 5조각)를 빼고 1개 메시지로.
#                     전체 근거는 MongoDB results 에만 남긴다.
# 20261213 | CLAUDE | save_triple·next_execution_history_id 가 collection·object_code·program_id 를 인자로 받음
#                     (기본값 = 이 파일 상수, 기존 동작 동일). stock_orchestrator_agent 가 재사용.
# 20261213 | CLAUDE | crontab 실행 시각 07:00 → 08:10 변경 준비(KRX 08:00 갱신). 실제 crontab 반영은 승인 대기.
#                     주석 현행화.
# 20261213 | CLAUDE | 사용자 요청: 국내 보유 종목 순이익 추이 조회(DART corpCode → fnlttSinglAcnt 당기순이익) 추가.
#                     find_corp_code / parse_corp_code / net_income_row / fetch_net_income_trend. 오케스트레이터가 사용.
# =============================================================================
"""한국 20종목 일일 채점 보고서 에이전트 — SPS 3중 저장 + 텔레그램 발송.

왜 이 파일이 따로 있나
- global_stock_agent.py 의 analyse() 는 6개 시장 공통 보고기간을 Gemini 검색으로 정하는데,
  그 검색이 grounding 없이 돌아와 채점이 보류된다(2026-12-07 규명). 한국 구간만 고쳐도
  공통 보고기간이 실패하면 전체가 보류되므로, 정상 동작 중인 그 파일을 건드리지 않고
  국내 전용 보고서를 따로 둔다(사용자 승인 B2안).
- 채점 로직은 복제하지 않는다. score_korea20_agent.main() 을 그대로 호출해 결과를 받는다.

공통 모듈 사용 (일반지침 4)
- 설정: 루트 config.py
- DB:   common/database.py 의 CommonDatabase.get_collection()
        (MongoClient 를 직접 만들지 않는다. 접속·검증은 공통 모듈에 맡긴다)
- 유틸: common/common_function.py 의 logger, send_telegram_message

처리 순서 (LangGraph 그래프 노드)
  score_stocks   : score_korea20_agent.main() 으로 20종목 채점 (DART + KIS, LLM 검색 없음)
  format_report  : 사람이 읽는 요약문 생성(70점 이상 후보·상위 5종목·KRX 대조 개수·KIS 기준일, 1개 메시지 분량).
                   preview 면 여기서 END
  save_triple    : SPS 3중 저장 — MariaDB sp_execution_history + MongoDB 문서
                   + sp_object_execution_link (MariaMongoWriteService 로 묶고,
                   세 저장이 모두 성공할 때만 MariaDB commit).
                   같은 날 이미 발송됐으면 여기서 END
  send_telegram  : 텔레그램 발송 후 message_id 를 같은 문서에 기록

실행 상태는 logs/korea_daily_report_agent/checkpoints.sqlite 에 SqliteSaver 로 남는다.
중단된 실행은 같은 thread_id 로 다시 호출하면 끝난 노드를 건너뛰고 이어서 돈다.

발송 규칙 (2026-12-07 사용자 승인)
- common/common_function.py 의 send_telegram_message 로 요약문을 보낸다.
- 텔레그램 길이 제한이 있어 3,800자 경계에서 줄 단위로 나눠 보낸다.
- 중복 발송 방지: 같은 run_date 문서에 sent_message_ids 가 이미 있으면 보내지 않는다.
  _id 는 실행 시도 ID(execution_history_id)이므로 날짜 조회는 run_date 로 한다.
- 저장이 실패하면 발송하지 않는다. 발송은 됐는데 기록이 없으면 다음 실행에서
  중복 발송이 되기 때문이다.

실행
  python stock_agent/korea_daily_report_agent.py             # 채점 + 저장 + 발송
  python stock_agent/korea_daily_report_agent.py --preview   # 채점 + 출력만 (저장·발송 없음)

이름 변경 이력
- 2026-12-08: korea_daily_report.py → korea_daily_report_agent.py (사용자 요청).
  Repository 에 이미 저장된 PROGRAM_ID·OBJECT_CODE 는 바꾸지 않았다. 과거 저장 증빙과
  대조가 끊기기 때문이다.
- 2026-12-09: 폴더명 오타 stack_agent/ → stock_agent/ (사용자 요청). import·경로·주석만 바꿨고
  PROGRAM_ID·OBJECT_CODE 등 Repository 저장값은 그대로 둔다.

안전 원칙
- 조회, MongoDB 쓰기, 텔레그램 발송만 한다. 주문 기능은 없고 파일을 지우지 않는다.
- 접속 정보·토큰은 config 와 공통 모듈이 읽으며 값을 출력하지 않는다.
- 하드 제외(스킬 2-2)가 적용되지 않았으므로 문서와 요약문에 '선정'이라는 말을 쓰지 않는다.
  'score70_only', '점수 상위 후보'로만 표기한다.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from common.common_function import logger, send_telegram_message  # noqa: E402
from common.database import (CommonDatabase, MariaMongoWriteService,  # noqa: E402
                             reserve_document_master_id)
from engine.common.repository_schema_guard import assert_schema_documented  # noqa: E402
from engine.identifier import IdentifierCoordinator  # noqa: E402
from stock_agent import score_korea20_agent  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
COLLECTION = 'stock_korea_daily_score'   # 실행 1회당 채점 결과 문서 1건
PASS_LINE = 70
CHUNK_LIMIT = 3800                       # 텔레그램 1건 길이 여유값

# --- SPS 3중 저장용 상수 (2026-12-07 사용자 지침) -------------------------------
# 이 컬렉션의 sp_object. register_korea_score_object_agent.py 로 등록했다.
# ★ OBJECT_CODE·PROGRAM_ID 는 이미 MariaDB·MongoDB 에 저장된 값이다. 파일 이름이 바뀌어도
#   바꾸지 않는다. 바꾸면 2026-12-07~08 저장 증빙과 대조가 끊긴다.
OBJECT_CODE = 'MONGODB_STOCK_KOREA_DAILY_SCORE'
PROGRAM_ID = 'KOREA_DAILY_SCORE_REPORT'
ACTOR = 'Luckyboys'
CLIENT_IP = '127.0.0.1'
# Object 메타데이터를 읽는 Repository 역할. MongoDB 는 별도 연결을 쓴다.
REPOSITORY_ROLE = 'STORY'
# 3중 저장이 손대는 테이블. COMMENT 문서화 여부를 매 실행 앞에서 검증한다.
GUARDED_TABLES = ('sp_object', 'sp_execution_history', 'sp_object_execution_link')


def now_kst() -> datetime:
    """저장·로그 타임스탬프는 KST 를 쓴다."""
    return datetime.now(KST)


# --- 보유 종목 조치 조건: DART 순이익 추이 (2026-12-13 사용자 요청) --------------------
# 왜 여기 두나: 국내 종목 DART 조회는 한국 보고서 에이전트 소관이다. stock_orchestrator_agent 의
#   보유 종목 조치 조건(iM금융지주 '다음 분기에도 순이익 감소가 이어지면 비중 축소 검토')이 불러 쓴다.
# 경로: DART corpCode.xml(종목코드 → 고유번호, dart_corp_codes.fetch_corp_code_zip 재사용)
#       → fnlttSinglAcnt.json(단일회사 주요계정, 연결 CFS)의 '당기순이익' 당기·전년 동기 누계.
# 호출 함수는 score_korea20_agent.dart / number 를 그대로 쓴다(인증키를 예외 메시지에 넣지 않음).
NET_INCOME_PREFIX = '당기순이익'
# 최신 보고서부터 찾는 순서(보고서 코드, 표시 이름). 사업보고서는 직전 연도로 찾는다.
NET_INCOME_REPORTS = (('11014', '3분기'), ('11012', '반기'), ('11013', '1분기'))
CORP_CODE_CACHE = ROOT / 'logs' / 'korea_daily_report_agent' / 'corp_codes.json'


def parse_corp_code(zip_bytes: bytes, stock_code: str) -> str | None:
    """corpCode.xml ZIP 에서 종목코드의 고유번호(corp_code)를 찾는다. 없으면 None(추측하지 않는다)."""
    import io
    import zipfile
    from xml.etree import ElementTree
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        root = ElementTree.fromstring(archive.read(archive.namelist()[0]))
    for item in root.iter('list'):
        if (item.findtext('stock_code') or '').strip() == stock_code:
            return (item.findtext('corp_code') or '').strip() or None
    return None


def find_corp_code(stock_code: str) -> str | None:
    """종목코드(6자리)의 DART 고유번호를 찾는다. 찾으면 캐시 파일에 남겨 다음 실행에서 재조회하지 않는다.

    - 먼저 score_korea20_agent.TARGETS(이미 확인된 20종목)와 캐시 파일을 본다.
    - 없으면 corpCode.xml ZIP 을 한 번 받아 찾는다. 키가 없거나 ZIP 이 아니면 None(미확인).
    """
    known = {code: corp for code, _name, corp, _fin in score_korea20_agent.TARGETS}
    if stock_code in known:
        return known[stock_code]
    cache: dict = {}
    if CORP_CODE_CACHE.exists():
        try:
            cache = json.loads(CORP_CODE_CACHE.read_text(encoding='utf-8'))
        except ValueError:
            cache = {}
    if cache.get(stock_code):
        return cache[stock_code]
    key = os.getenv('DART_API_KEY', '')
    if not key:
        return None
    from stock_agent import dart_corp_codes
    payload = dart_corp_codes.fetch_corp_code_zip(key)
    if not payload.startswith(b'PK'):
        return None
    corp = parse_corp_code(payload, stock_code)
    if corp:
        cache[stock_code] = corp
        CORP_CODE_CACHE.parent.mkdir(parents=True, exist_ok=True)
        CORP_CODE_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding='utf-8')
    return corp


def net_income_row(rows: list[dict] | None) -> tuple[float | None, float | None]:
    """fnlttSinglAcnt 응답 list 에서 연결(CFS) 당기순이익의 (당기 누계, 전년 동기 누계)를 꺼낸다.

    누계(add_amount)가 없으면 해당 기간 값(amount)을 쓴다. 못 찾으면 (None, None).
    """
    number = score_korea20_agent.number
    for row in rows or []:
        name = (row.get('account_nm') or '').replace(' ', '')
        if row.get('fs_div', 'CFS') != 'CFS' or not name.startswith(NET_INCOME_PREFIX):
            continue
        this = number(row.get('thstrm_add_amount')) or number(row.get('thstrm_amount'))
        prev = number(row.get('frmtrm_add_amount')) or number(row.get('frmtrm_amount'))
        return this, prev
    return None, None


def fetch_net_income_trend(stock_code: str, year: int | None = None, reports: int = 2) -> dict:
    """최근 보고서(최신순) reports 건의 연결 당기순이익 누계와 전년 동기 대비 증감률(%)을 돌려준다.

    찾는 순서: 올해 3분기 → 반기 → 1분기 → 직전 연도 사업보고서. 값이 있는 보고서만 쓴다.
    실패는 예외 대신 error 에 이유를 남긴다(호출한 쪽이 '미확인' 처리). 금액 단위는 원.
    """
    key = os.getenv('DART_API_KEY', '')
    if not key:
        return {'reports': [], 'error': 'DART 키 미설정'}
    corp = find_corp_code(stock_code)
    if not corp:
        return {'reports': [], 'error': 'DART corp_code 미확인'}
    year = year or now_kst().year
    plan = [(year, code, label) for code, label in NET_INCOME_REPORTS] + [(year - 1, '11011', '사업')]
    found: list[dict] = []
    for bsns_year, code, label in plan:
        data = score_korea20_agent.dart('fnlttSinglAcnt.json', dict(
            crtfc_key=key, corp_code=corp, bsns_year=str(bsns_year), reprt_code=code, fs_div='CFS'))
        this, prev = net_income_row(data.get('list'))
        if this is None or not prev:
            continue
        found.append(dict(period=f'{bsns_year} {label}', this=this, prev=prev,
                          yoy_pct=round((this - prev) / abs(prev) * 100, 2)))
        if len(found) >= reports:
            break
    return {'reports': found, 'error': None if found else '당기순이익 자료 없음'}


def build_report(results: list[dict], asof: str) -> str:
    """사람이 읽는 요약문을 만든다. 하드 제외 미적용이라 '선정'이라 쓰지 않는다.

    2026-12-13 사용자 요청: 20종목 × 7항목 근거를 모두 싣던 본문(약 18,000자)이 텔레그램
    5조각으로 나뉘어 발송됐다. 본문은 메시지 1개(CHUNK_LIMIT 이하)로 줄이고, 종목별 전체 근거는
    MongoDB 문서의 results 필드에만 남긴다(저장 내용은 그대로라 근거는 사라지지 않는다).
    """
    ordered = sorted(results, key=lambda r: (r['total'], r['price_bonus']), reverse=True)
    top = [r for r in ordered if r['total'] >= PASS_LINE]

    lines = [f'한국 20종목 채점 | {asof} KST',
             f'채점 {len(results)}종목 · 70점 이상 {len(top)}종목',
             '']
    if top:
        lines.append('[70점 이상 — 점수 상위 후보]')
        for rank, row in enumerate(top, start=1):
            lines.append(f"{rank}. {row['name']}({row['stock']}) {row['total']}점 "
                         f"· {int(row['close']):,}원 · 가격점수 {row['price_bonus']}")
            # 0점 항목을 함께 적어야 '왜 통과했는지'와 '무엇이 비었는지'가 바로 보인다.
            zero = [e['항목'] for e in row['evidence'] if e['점수'] == 0]
            if zero:
                lines.append(f"   0점 항목: {', '.join(zero)}")
    else:
        lines.append('[70점 이상 없음]')

    lines.append('')
    lines.append('[상위 5종목 총점]')
    for row in ordered[:5]:
        lines.append(f"- {row['name']} {row['total']}점")

    lines.append('')
    # KRX 공식 Open API 종가 대조 결과는 종목별로 나열하지 않고 상태별 개수만 적는다.
    counts: dict[str, int] = {}
    for row in ordered:
        status = (row.get('krx_check') or {}).get('status', '미확인')
        counts[status] = counts.get(status, 0) + 1
    lines.append('[KRX 종가 대조] ' + (' · '.join(f'{k} {v}' for k, v in counts.items())
                                     if counts else '대상 없음'))
    price_dates = sorted({r.get('price_date') for r in ordered if r.get('price_date')})
    lines.append(f"KIS 일봉 기준일: {', '.join(price_dates) if price_dates else '미확인'}")
    lines.append(f'종목별 항목 근거(지표·실측값·구간·출처)는 MongoDB {COLLECTION} 문서의 '
                 'results 에 저장됩니다.')
    lines.append('')

    lines.append('※ 하드 제외(계속기업·감사의견·FCF 3년·차환위험) 미적용. '
                 '70점 초과는 점수 상위 후보일 뿐 선정이 아닙니다.')
    lines.append('※ 가치 점수의 비교 모집단은 KRX 시가총액 상위 200종목(KOSPI200 근사, 업종 중앙값 아님).')
    lines.append('※ 금융지주 3종목은 지표 불일치로 수요·이익·재무를 미확인(0점) 처리했습니다.')
    lines.append('※ 리서치이며 수익 보장이 아닙니다. 주문 기능은 없습니다.')
    return '\n'.join(lines)


def open_mongodb() -> CommonDatabase:
    """MongoDB 전용 공통 DB 객체를 연다. MongoClient 를 직접 만들지 않는다.

    connect_mariadb=False 가 반드시 필요하다. 기본값(True)이면 생성자가
    database_role='STORY_PLATFORM' 의 MariaDB 설정을 찾다가
    ValueError: Database role is not registered 로 실패한다(2026-12-07 실행에서 확인).
    MariaDB 는 REPOSITORY_ROLE 로 따로 연다.
    """
    return CommonDatabase(connect_mariadb=False, connect_mongodb=True)


def saved_report(document_id: str) -> dict:
    """저장된 보고서 한 건의 원문과 발송 영수증만 조회한다."""
    mongodb = open_mongodb()
    try:
        collection = mongodb.get_collection(COLLECTION)
        row = collection.find_one({'_id': document_id}, {'report': 1, 'sent_message_ids': 1})
        if not row or not isinstance(row.get('report'), str) or not row['report'].strip():
            raise ValueError('저장된 보고서 원문 없음')
        return row
    finally:
        mongodb.close()


def registered_objects(repository: CommonDatabase, object_codes: tuple) -> dict:
    """3중 저장에 필요한 sp_object 메타데이터를 읽는다.

    값을 코드에 적지 않고 Repository 에서 읽는다. 하나라도 없으면 멈춘다.
    없는데 INSERT 를 시도하면 FK(fk_sp_object_execution_attempt_object)로 실패한다.
    """
    placeholders = ', '.join(['%s'] * len(object_codes))
    rows = repository.fetch_all(
        f"""SELECT object_id, object_code, object_name, object_level,
                   identifier_target_code, target_identifier_field,
                   sequence_scope_code, sequence_length, business_code, domain_code
            FROM sp_object
            WHERE object_code IN ({placeholders})
              AND active_yn = 'Y' AND status_code = 'ACTIVE' AND deleted_dt IS NULL""",
        tuple(object_codes),
    )
    found = {row['object_code']: row for row in rows}
    missing = [code for code in object_codes if code not in found]
    if missing:
        raise RuntimeError(f'sp_object 등록이 먼저 필요하다: {missing}')
    return found


def next_execution_history_id(repository: CommonDatabase, history_class: dict,
                              program_id: str = PROGRAM_ID) -> str:
    """실행 이력 ID 를 IdentifierCoordinator 로 발급한다.

    FastAPI/LangGraph/agent_memory.py 의 _next_execution_id 와 같은 절차다.
    이 값이 sp_execution_history.execution_history_id,
    sp_object_execution_link.object_attempt_id, MongoDB 문서의 _id 로 함께 쓰인다.
    2026-12-13: stock_orchestrator_agent 가 재사용하도록 program_id 를 인자로 받는다
    (기본값은 이 파일의 PROGRAM_ID 라 기존 동작은 그대로다).
    """
    column = repository.fetch_one(
        """SELECT character_maximum_length FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s AND column_name = %s""",
        (repository.database_name, 'sp_execution_history', 'execution_history_id'),
    )
    if not column or not column.get('character_maximum_length'):
        raise RuntimeError('sp_execution_history.execution_history_id 메타데이터 없음')

    coordinator = IdentifierCoordinator(repository)
    request, prepared = coordinator.prepare_registered_object(
        object_metadata=history_class, created_by=ACTOR, updated_by=ACTOR,
        client_ip=CLIENT_IP, program_id=program_id,
    )
    coordinator.acquire(prepared)
    try:
        repository.begin()
        try:
            identifier = coordinator.resolve(
                request=request, prepared=prepared,
                maximum_length=int(column['character_maximum_length']),
            ).identifier
            repository.commit()
            return identifier
        except Exception:
            repository.rollback()
            raise
    finally:
        coordinator.release(prepared)


def save_triple(document: dict, collection: str = COLLECTION,
                object_code: str = OBJECT_CODE,
                program_id: str = PROGRAM_ID) -> dict:
    """MariaDB 실행이력 + MongoDB 문서 + sp_object_execution_link 를 3중 저장한다.

    사용자 지침의 '실행 저장' 흐름이다.
      6. MariaMongoWriteService 시작
      7. sp_execution_history, MongoDB 문서, sp_object_execution_link 를 같은 writer 로 입력
      8. 세 저장이 모두 성공하면 MariaDB commit
    실패하면 MariaDB rollback 과 MongoDB 보상 삭제가 일어난다(MariaMongoWriteService.__exit__).
    부분 성공은 보고하지 않는다.

    2026-12-13: stock_orchestrator_agent 가 자기 컬렉션(stock_orchestrator_report)에 저장하도록
    collection / object_code / program_id 를 인자로 받는다. 기본값은 이 파일의 상수라 기존 동작은 그대로다.
    해당 object_code 가 sp_object 에 등록돼 있지 않으면 registered_objects 가 RuntimeError 로 멈춘다.

    문서에 넣는 키(사용자 지침):
      - sp_object_execution_link 의 mongodb_database_id / mongodb_collection_id /
        mongodb_document_master_id 를 MongoDB 문서에도 같은 값으로 넣어 대조할 수 있게 한다.
      - 감사 필드는 생성 시 created_dt / created_by / client_ip / program_id 만 넣는다.
        updated_* 와 deleted_* 는 실제 수정·삭제가 일어날 때만 넣는다(의미 없는 null 금지).
    """
    repository = CommonDatabase(database_role=REPOSITORY_ROLE, connect_mongodb=False)
    mongodb = open_mongodb()
    try:
        # 매 실행 앞에서 COMMENT 문서화 여부를 검증한다.
        assert_schema_documented(repository, repository.database_name, GUARDED_TABLES)

        objects = registered_objects(
            repository, (object_code, 'MDB', 'MCM', 'EXECUTION_HISTORY'))
        collection_object = objects[object_code]
        database_object = objects['MDB']
        master_object = objects['MCM']

        # 실행 시도 ID. MongoDB _id 와 link 의 object_attempt_id 로 같이 쓴다.
        attempt_id = next_execution_history_id(repository, objects['EXECUTION_HISTORY'], program_id)
        # Level 4 문서 ID. MCM 클래스 ID 를 재사용하지 않는다(common/database.py 규칙).
        document_master_id = reserve_document_master_id(
            repository, master_object, ACTOR, CLIENT_IP, program_id)

        created_dt = now_kst()
        document.update({
            '_id': attempt_id,
            'mongodb_database_id': database_object['object_id'],
            'mongodb_collection_id': collection_object['object_id'],
            'mongodb_document_master_id': document_master_id,
            'created_dt': created_dt,
            'created_by': ACTOR,
            'client_ip': CLIENT_IP,
            'program_id': program_id,
        })

        with MariaMongoWriteService(repository, mongodb) as writer:
            # 7-1 실행 이력을 RUNNING 으로 먼저 남긴다.
            writer.execute_verified_mariadb(
                """INSERT INTO sp_execution_history
                   (execution_history_id, trace_id, engine_code, object_code,
                    object_id, generated_identifier, repository_status_code,
                    mongodb_status_code, execution_status_code, history_status_code,
                    created_by, program_id, client_ip)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (attempt_id, attempt_id, 'OBJECT_RUNTIME', object_code,
                 collection_object['object_id'], document_master_id, 'READY', 'READY',
                 'RUNNING', 'READY', ACTOR, program_id, CLIENT_IP),
                expected_affected_rows=1,
            )

            # 7-2 MongoDB 문서. 실패 시 이 문서만 보상 삭제된다.
            writer.insert_mongodb_document(
                collection_name=collection, document=document,
                compensation_filter={'_id': attempt_id},
            )

            # 7-3 실행 링크. MongoDB 문서와 Repository Object 를 잇는다.
            writer.execute_verified_mariadb(
                """INSERT INTO sp_object_execution_link
                   (object_attempt_id, object_id, target_object_id,
                    execution_link_type_code, mongodb_database_id,
                    mongodb_collection_id, mongodb_document_master_id,
                    created_by, client_ip, program_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (attempt_id, collection_object['object_id'], master_object['object_id'],
                 'MONGODB', database_object['object_id'], collection_object['object_id'],
                 document_master_id, ACTOR, CLIENT_IP, program_id),
                expected_affected_rows=1,
            )

            # 7-4 세 저장이 끝났으므로 실행 이력을 SUCCESS 로 갱신한다.
            writer.execute_verified_mariadb(
                """UPDATE sp_execution_history
                   SET repository_status_code = %s, mongodb_status_code = %s,
                       execution_status_code = %s, history_status_code = %s,
                       updated_by = %s, updated_dt = CURRENT_TIMESTAMP
                   WHERE execution_history_id = %s""",
                ('SUCCESS', 'SUCCESS', 'SUCCESS', 'SAVED', ACTOR, attempt_id),
                expected_affected_rows=1,
            )
        # 8. with 블록을 정상 종료하면 MariaDB commit 이 끝난 상태다.

        return dict(db=getattr(config, 'MONGO_DB', '미확인'), collection=collection,
                    document_id=attempt_id,
                    execution_history_id=attempt_id,
                    object_attempt_id=attempt_id,
                    mongodb_database_id=database_object['object_id'],
                    mongodb_collection_id=collection_object['object_id'],
                    mongodb_document_master_id=document_master_id)
    finally:
        mongodb.close()
        repository.close()


def split_message(text: str) -> list[str]:
    """줄 경계에서 CHUNK_LIMIT 이하로 나눈다. 한 줄이 한도를 넘으면 그 줄에서 끊는다."""
    chunks, pending = [], text
    while pending:
        if len(pending) <= CHUNK_LIMIT:
            chunks.append(pending)
            break
        cut = pending.rfind('\n', 0, CHUNK_LIMIT)
        if cut <= 0:
            cut = CHUNK_LIMIT
        chunks.append(pending[:cut])
        pending = pending[cut:].lstrip('\n')
    return chunks


def send_report(report: str) -> list:
    """요약문을 텔레그램으로 보내고 message_id 목록을 돌려준다.

    - 응답에 ok=True 와 message_id 가 없으면 실패로 보고 예외를 던진다.
      조용히 성공으로 처리하면 발송되지 않았는데 기록만 남는다.
    """
    sent = []
    for chunk in split_message(report):
        reply = send_telegram_message(chunk)
        message_id = (reply or {}).get('result', {}).get('message_id')
        if (reply or {}).get('ok') is not True or not message_id:
            raise RuntimeError('Telegram 응답 확인 필요')
        sent.append(message_id)
    return sent


# ---------------------------------------------------------------------------
# LangGraph 에이전트 (2026-12-07 사용자 요청)
# ---------------------------------------------------------------------------
# 왜 그래프로 바꾸나:
#   채점 → 본문 작성 → 3중 저장 → 발송은 단계마다 실패 지점이 다르고, 실패한 단계부터
#   다시 돌려야 한다. 체크포인트가 있으면 재실행 때 이미 끝난 단계를 건너뛸 수 있다.
#   stock_agent/global_stock_agent.py 의 그래프 규약(노드명·분기·SqliteSaver)을 그대로 따른다.
class AgentState(TypedDict, total=False):
    started_at: str          # 실행 시작 시각(ISO). 노드 사이에서 같은 시각을 쓴다.
    preview: bool            # True 면 저장·발송을 하지 않는다.
    run_date: str            # 실행일 YYYY-MM-DD. 중복 발송 판정 키.
    results: list            # score_korea20_agent.main() 의 채점 결과
    report: str              # 사람이 읽는 본문. 미리보기와 실발송이 같은 본문을 쓴다.
    previous_sent: list      # 같은 날 이미 발송된 message_id 목록
    saved: dict              # save_triple() 결과(문서ID·링크 3키)
    sent_message_ids: list   # 이번 실행에서 발송한 message_id 목록


# 채점만 수행한다. DART·KIS 1차 자료만 쓰고 LLM 검색은 쓰지 않는다.
def score_node(state: AgentState) -> dict:
    """score_korea20_agent.main() 을 호출해 20종목 채점 결과를 상태에 넣는다.

    채점 로직을 복제하지 않는다. 결과가 0건이면 뒤 단계가 의미 없으므로 멈춘다.
    """
    results = score_korea20_agent.main()
    if not results:
        raise RuntimeError('채점 결과 0건 — 저장·발송하지 않는다')
    return {'results': results}


# 미리보기와 실발송이 똑같이 쓰는 본문을 만든다.
def report_node(state: AgentState) -> dict:
    """채점 결과로 요약문을 만들고 표준출력에도 찍는다."""
    started = datetime.fromisoformat(state['started_at'])
    base_report = build_report(state['results'], started.strftime('%Y-%m-%d %H:%M:%S'))
    report = append_verdict_memory_section(base_report, state.get('results') or [])
    print(report)
    return {'report': report}


def append_verdict_memory_section(base_report: str, results: list) -> str:
    """사후 판정(verdict_json)이 축적된 과거 점수를 회상해 보고서 본문에 안전하게 결합한다."""
    try:
        from stock_agent.harness2_memory_prompt_controller import (
            Harness2MemoryStore,
            compose_daily_report_from_store,
            score_doc_to_experience,
        )

        mongodb = open_mongodb()
        try:
            raw_docs = list(mongodb.find(COLLECTION, {}, sort=[('_id', -1)], limit=100) or [])
        finally:
            mongodb.close()

        memories = []
        for doc in raw_docs:
            exp = score_doc_to_experience(doc, include_pending=False)
            if exp is not None:
                memories.append(exp)
        if not memories:
            return base_report

        top_names = ' '.join(
            str(row.get('name') or '')
            for row in sorted(results or [], key=lambda r: float(r.get('total') or 0), reverse=True)[:5]
        ).strip()
        store = Harness2MemoryStore(memories)
        return compose_daily_report_from_store(base_report, query=top_names, store=store, chunk_limit=CHUNK_LIMIT)
    except Exception as exc:
        logger.warning('harness2 사후 판정 메모리 결합 건너뜀: %s', exc)
        return base_report


# MariaDB 실행이력 + MongoDB 문서 + sp_object_execution_link 를 한 번에 저장한다.
def save_node(state: AgentState) -> dict:
    """보고서를 저장하고 다음 노드가 사용할 문서 ID를 돌려준다."""
    started = datetime.fromisoformat(state['started_at'])
    document = dict(
        run_date=state['run_date'],
        run_at_kst=started.strftime('%Y-%m-%d %H:%M:%S'),
        pass_line=PASS_LINE,
        scored=len(state['results']),
        score70_only=sum(1 for r in state['results'] if r['total'] >= PASS_LINE),
        hard_exclusion_applied=False,          # 스킬 2-2 미적용 사실을 문서에도 남긴다
        selection_status='점수 상위 후보(선정 아님)',
        value_pool='KRX 시가총액 상위 200종목(KOSPI200 근사, KRX 실패 시 KODEX200 상위 30) — 업종 중앙값 아님',
        report=state['report'],
        results=state['results'],
    )
    # 실패하면 save_triple 안에서 MariaDB rollback 과 MongoDB 보상 삭제가 끝난다.
    # 예외를 그대로 올려 그래프를 멈춘다. 저장 없이 발송하지 않는다.
    saved = save_triple(document)
    logger.info('korea_daily_report_agent 3중 저장 완료 %s', saved['document_id'])
    return {'saved': saved, 'previous_sent': [], 'sent_message_ids': []}


# 텔레그램으로 보내고 그 결과를 같은 문서에 기록한다.
def send_node(state: AgentState) -> dict:
    """본문을 발송하고 message_id 를 저장 문서에 기록한다.

    이 기록이 다음 실행의 중복 발송을 막는다. 실제 수정이므로 updated_* 를 함께 넣는다.
    """
    row = saved_report(state['saved']['document_id'])
    if row.get('sent_message_ids'):
        return {'previous_sent': row['sent_message_ids'], 'sent_message_ids': []}
    sent_ids = send_report(row['report'])
    mongodb = open_mongodb()
    try:
        mongodb.get_collection(COLLECTION).update_one(
            {'_id': state['saved']['document_id']},
            {'$set': {'sent_message_ids': sent_ids,
                      'sent_at_kst': now_kst().strftime('%Y-%m-%d %H:%M:%S'),
                      'updated_dt': now_kst(),
                      'updated_by': ACTOR}})
    finally:
        mongodb.close()
    logger.info('korea_daily_report_agent 발송 완료 %s', sent_ids)
    return {'sent_message_ids': sent_ids}


# 채점·본문 작성·3중 저장 노드를 연결하고 미리보기는 종료, 실발송은 전송 노드로 분기한다.
def build_app(conn):
    """채점 → 보고서 작성 → 3중 저장 → 실발송 노드를 연결하고 실행 상태를 SQLite에 저장한다.

    분기 두 곳:
      format_report 뒤 : preview 면 저장도 발송도 하지 않고 종료한다.
      save_triple 뒤   : 저장된 문서의 발송 영수증을 확인한다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('score_stocks', score_node)
    workflow.add_node('format_report', report_node)
    workflow.add_node('save_triple', save_node)
    workflow.add_node('send_telegram', send_node)
    workflow.set_entry_point('score_stocks')
    workflow.add_edge('score_stocks', 'format_report')
    workflow.add_conditional_edges('format_report', lambda s: 'preview' if s['preview'] else 'save',
                                   {'preview': END, 'save': 'save_triple'})
    workflow.add_edge('save_triple', 'send_telegram')
    workflow.add_edge('send_telegram', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


# 실행 잠금을 잡고 SQLite 체크포인트를 열어 그래프를 실행하거나 중단된 지점에서 재개한다.
def main() -> None:
    parser = argparse.ArgumentParser(
        description='한국 20종목 채점 보고서 에이전트(3중 저장 + 텔레그램)')
    parser.add_argument('--preview', action='store_true',
                        help='채점과 출력만 하고 저장·발송을 하지 않는다')
    parser.add_argument('--send-saved', metavar='DOCUMENT_ID', help='저장한 보고서 한 건의 원문 발송')
    args = parser.parse_args()

    now = now_kst()
    run_date = now.date().isoformat()
    logger.info('korea_daily_report_agent 시작 preview=%s', args.preview)

    # 2026-12-08 파일 이름 변경에 맞춰 상태 폴더도 _agent 로 옮겼다.
    # 이전 폴더 logs/korea_daily_report 는 지우지 않고 그대로 둔다(원본 보존).
    # 그 안의 2026-12-07~08 체크포인트는 모두 끝까지 돈 실행이라 재개할 것이 없다.
    state_dir = ROOT / 'logs' / 'korea_daily_report_agent'
    state_dir.mkdir(parents=True, exist_ok=True)
    # 같은 시각에 두 번 돌면 발송이 겹치므로 배타 잠금을 잡는다. 이미 돌고 있으면 바로 끝낸다.
    with (state_dir / 'run.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.warning('korea_daily_report_agent 이미 실행 중 — 이번 호출은 건너뛴다')
            print(json.dumps(dict(saved=False, sent=False, reason='이미 실행 중'),
                             ensure_ascii=False))
            return

        if args.send_saved:
            if args.preview:
                print(saved_report(args.send_saved)['report'])
            else:
                print(json.dumps(send_node({'saved': {'document_id': args.send_saved}})))
            return
        # 날짜별 실발송과 매번 새로 만드는 미리보기 기록을 구분한다.
        thread_id = f'preview-{uuid4()}' if args.preview else f'daily-{run_date}'
        config = {'configurable': {'thread_id': thread_id}}
        with closing(sqlite3.connect(state_dir / 'checkpoints.sqlite',
                                     check_same_thread=False)) as conn:
            app = build_app(conn)
            inputs = {'started_at': now.isoformat(), 'preview': args.preview,
                      'run_date': run_date}
            try:
                # 중단된 실행이 있으면 inputs 대신 None 을 넘겨 그 지점에서 재개한다.
                result = app.invoke(None if app.get_state(config).next else inputs, config)
            except Exception as exc:
                logger.exception('korea_daily_report_agent 실패')
                print(json.dumps(dict(saved=False, sent=False,
                                      error_type=type(exc).__name__,
                                      error=str(exc)[:200]), ensure_ascii=False))
                raise SystemExit(1)

            saved = result.get('saved') or {}
            sent_ids = result.get('sent_message_ids') or []
            previous = result.get('previous_sent') or []
            print(json.dumps(dict(preview=args.preview,
                                  saved=bool(saved),
                                  sent=bool(sent_ids),
                                  reason=('--preview 라 저장도 발송도 하지 않음' if args.preview
                                          else '이 보고서는 이미 발송됨' if previous and not sent_ids
                                          else ''),
                                  sent_message_ids=sent_ids,
                                  previous_sent_message_ids=previous,
                                  thread_id=thread_id,
                                  **saved), ensure_ascii=False))


if __name__ == '__main__':
    main()
