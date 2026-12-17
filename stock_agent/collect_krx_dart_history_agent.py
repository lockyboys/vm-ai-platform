# =============================================================================
# File Name   : stock_agent/collect_krx_dart_history_agent.py
# Purpose     : 배점 검증용 과거 자료(KRX 유가증권 전 종목 일별 시세 + DART 실적·현금흐름·배당) 수집 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : score_weight_validation_agent.py 가 읽는 로컬 SQLite 캐시를 채운다. 조회만 하며 발송·DB 쓰기는 없다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: "배점 숫자와 75점 통과선 근거 확보", 수집 에이전트 + 배점 검증 에이전트)
# =============================================================================
"""KRX·DART 과거 자료 수집 에이전트.

왜 필요한가 (2026-12-13)
- 20종목 × 14시점(약 280개 관측)으로는 배점 숫자를 정할 수 없다. 유가증권 전 종목(약 800~950개) ×
  2015~현재 월별(약 130시점)로 표본을 키워야 항목별 예측력(IC)의 t-값을 계산할 수 있다.
- 각 시점의 '그날 상장 종목'을 KRX 일별매매정보로 받으므로, 이후 상장폐지된 종목도 들어가 생존 편향이 줄어든다.

수집 대상과 경로 (조회 전용)
  ① KRX 유가증권 일별매매정보 /svc/apis/sto/stk_bydd_trd (basDd 하루 1회 = 그날 전 종목)
     필드: ISU_CD·ISU_NM·TDD_OPNPRC·TDD_HGPRC·TDD_LWPRC·TDD_CLSPRC·ACC_TRDVOL·ACC_TRDVAL·MKTCAP·LIST_SHRS
     호출은 krx_openapi_probe.call 재사용(키는 AUTH_KEY 헤더에만). 하루 한도 10,000회(krx_openapi_probe 주석).
  ② DART 고유번호 corpCode.xml (dart_corp_codes.fetch_corp_code_zip 재사용) — 종목코드 → corp_code 전체 표
  ③ DART 다중회사 주요계정 fnlttMultiAcnt.json — 한 번에 최대 100개사(매출액·영업이익·당기순이익·자본총계 등)
  ④ DART 단일회사 전체 재무제표 fnlttSinglAcntAll.json — 영업활동현금흐름(회사·보고서마다 1회)
  ⑤ DART 배당 alotMatter.json — 보통주 주당 현금배당금(회사·연도마다 1회, 사업보고서)
  DART 호출은 score_korea20_agent.dart 재사용(인증키를 예외 메시지에 넣지 않음).

하루 호출 예산 (재실행하면 이어서 수집)
- KRX_DAILY_BUDGET = 9,000 (한도 10,000). DART_DAILY_BUDGET = 18,000.
  ※ DART 일일 한도는 20,000회로 알려져 있으나 이 저장소에서 확인한 근거는 없다(미확인). 그래서 여유를 둔다.
- 예산을 다 쓰면 그 단계에서 멈추고 summary 에 '예산 소진 — 내일 다시 실행'을 남긴다. 이미 받은 것은 건너뛴다.
- 예상 호출 수: KRX 약 4,400회(2015-01-01~어제, 휴장일 포함 달력일), DART 주요계정 약 500회,
  현금흐름 약 3만~4만 회, 배당 약 1만 회 → 전체 2~3일에 나눠 끝난다.

저장 위치 (로컬 캐시, Repository 가 아님)
- data/stock_history/krx_dart_history.sqlite. 대량 시계열 캐시라 SPS 3중 저장 대상이 아니다.
  검증 결과(요약 JSON)만 score_weight_validation_agent 가 logs 아래에 남긴다.

LangGraph 구성 (build_app 참고)
    check_keys ─┬─(키 없음)→ report_missing_keys → END
                └─(키 있음)→ collect_krx_days ─┬─(예산 소진)→ summarize → END
                                               └→ collect_corp_codes → collect_dart_main ─┬─(소진)→ summarize
                                                  └→ collect_dart_cashflow ─┬─(소진)→ summarize
                                                     └→ collect_dart_dividend → summarize → END

한계 (결과 해석 때 함께 보고)
- KRX 종가는 수정주가가 아니다. 분할·병합은 검증 에이전트가 상장주식수 변화로 보정한다(완전하지 않음).
- corpCode.xml 에 종목코드가 남아 있지 않은 상장폐지 회사는 DART 자료를 못 붙일 수 있다(매칭률을 보고한다).
- 대상은 유가증권 시장만이다(코스닥 일별매매정보는 이용 신청 안 함).
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import zipfile
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 원본 에이전트를 import 하면 DART·KRX 키 이름이 환경변수로 올라온다(값은 출력하지 않는다).
from stock_agent import krx_openapi_probe  # noqa: E402
from stock_agent import score_korea20_agent as scorer  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
DB_PATH = ROOT / 'data' / 'stock_history' / 'krx_dart_history.sqlite'
STATE_DIR = ROOT / 'logs' / 'collect_krx_dart_history_agent'
KRX_PATH = '/svc/apis/sto/stk_bydd_trd'
START = date(2015, 1, 1)                 # DART 재무 API 가 2015년부터 제공된다.
KRX_DAILY_BUDGET = 9_000                 # KRX 하루 한도 10,000회
DART_DAILY_BUDGET = 18_000               # DART 하루 한도(약 20,000회, 미확인)보다 낮게
MULTI_BATCH = 100                        # fnlttMultiAcnt 한 번에 넣는 회사 수(최대 100)
REPORTS = ('11013', '11012', '11014', '11011')   # 1분기·반기·3분기·사업보고서
CASHFLOW_NAMES = scorer.CASHFLOW_NAMES  # ('영업활동현금흐름', '영업활동으로인한현금흐름')

SCHEMA = """
CREATE TABLE IF NOT EXISTS krx_daily (bas_dd TEXT, isu_cd TEXT, isu_nm TEXT, open REAL, high REAL, low REAL,
    close REAL, volume REAL, value REAL, mktcap REAL, shares REAL, PRIMARY KEY (bas_dd, isu_cd));
CREATE TABLE IF NOT EXISTS krx_day_done (bas_dd TEXT PRIMARY KEY, rows INTEGER);
CREATE TABLE IF NOT EXISTS corp_codes (stock_code TEXT PRIMARY KEY, corp_code TEXT, corp_name TEXT);
CREATE TABLE IF NOT EXISTS dart_main (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, fs_div TEXT, account_nm TEXT,
    thstrm REAL, thstrm_add REAL, frmtrm REAL, frmtrm_add REAL,
    PRIMARY KEY (corp_code, bsns_year, reprt_code, fs_div, account_nm));
CREATE TABLE IF NOT EXISTS dart_cashflow (corp_code TEXT, bsns_year TEXT, reprt_code TEXT, ocf REAL,
    PRIMARY KEY (corp_code, bsns_year, reprt_code));
CREATE TABLE IF NOT EXISTS dart_dividend (corp_code TEXT, bsns_year TEXT, dps REAL, PRIMARY KEY (corp_code, bsns_year));
CREATE TABLE IF NOT EXISTS done (stage TEXT, key TEXT, status TEXT, PRIMARY KEY (stage, key));
CREATE TABLE IF NOT EXISTS api_calls (day TEXT, source TEXT, count INTEGER, PRIMARY KEY (day, source));
"""


# ---------------------------------------------------------------------------
# 순수 함수 (외부 호출 없음 — tests/test_collect_krx_dart_history_agent.py 에서 검사)
# ---------------------------------------------------------------------------
def open_db(path: Path = DB_PATH) -> sqlite3.Connection:
    """캐시 DB 를 열고 테이블을 만든다(없으면)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def krx_row(row: dict) -> tuple | None:
    """KRX 응답 1행을 krx_daily 레코드로 바꾼다. 종목코드·종가가 없으면 None(버린다)."""
    code = (row.get('ISU_CD') or '').strip()
    close = scorer.number(row.get('TDD_CLSPRC'))
    if not code or not close or close <= 0:
        return None
    n = scorer.number
    return (row.get('BAS_DD'), code, (row.get('ISU_NM') or '').strip(), n(row.get('TDD_OPNPRC')),
            n(row.get('TDD_HGPRC')), n(row.get('TDD_LWPRC')), close, n(row.get('ACC_TRDVOL')),
            n(row.get('ACC_TRDVAL')), n(row.get('MKTCAP')), n(row.get('LIST_SHRS')))


def calendar_days(start: date, end: date) -> list[str]:
    """start~end 달력일을 YYYYMMDD 로 돌려준다(휴장일은 KRX 가 빈 응답을 준다)."""
    return [(start + timedelta(days=i)).strftime('%Y%m%d') for i in range((end - start).days + 1)]


def parse_corp_table(zip_bytes: bytes) -> list[tuple[str, str, str]]:
    """corpCode.xml ZIP 에서 종목코드가 있는 회사만 (stock_code, corp_code, corp_name) 목록으로 돌려준다."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        root = ElementTree.fromstring(archive.read(archive.namelist()[0]))
    out = []
    for item in root.iter('list'):
        stock = (item.findtext('stock_code') or '').strip()
        corp = (item.findtext('corp_code') or '').strip()
        if stock and corp:
            out.append((stock, corp, (item.findtext('corp_name') or '').strip()))
    return out


def main_rows(rows: list[dict] | None, corp_by_stock: dict[str, str], year: str, reprt: str) -> list[tuple]:
    """fnlttMultiAcnt 응답 list 를 dart_main 레코드로 바꾼다. 회사는 corp_code 우선, 없으면 stock_code 로 찾는다."""
    n = scorer.number
    out = []
    for row in rows or []:
        corp = (row.get('corp_code') or '').strip() or corp_by_stock.get((row.get('stock_code') or '').strip())
        name = (row.get('account_nm') or '').replace(' ', '')
        if not corp or not name:
            continue
        out.append((corp, year, reprt, row.get('fs_div') or '', name, n(row.get('thstrm_amount')),
                    n(row.get('thstrm_add_amount')), n(row.get('frmtrm_amount')), n(row.get('frmtrm_add_amount'))))
    return out


def cashflow_value(rows: list[dict] | None) -> float | None:
    """fnlttSinglAcntAll 응답에서 영업활동현금흐름(당기 누계)을 찾는다. 없으면 None."""
    for row in rows or []:
        if (row.get('account_nm') or '').replace(' ', '') in CASHFLOW_NAMES:
            return scorer.number(row.get('thstrm_amount'))
    return None


def dividend_value(rows: list[dict] | None) -> float | None:
    """alotMatter 응답에서 보통주 주당 현금배당금(당기)을 찾는다. 없거나 '-'면 None."""
    for row in rows or []:
        if '주당 현금배당금' in (row.get('se') or '') and '보통' in (row.get('stock_knd') or '보통'):
            return scorer.number(row.get('thstrm'))
    return None


def batches(items: list, size: int) -> list[list]:
    """목록을 size 개씩 자른다(size 는 1 이상)."""
    if size < 1:
        raise ValueError('size 는 1 이상이어야 합니다')
    return [items[i:i + size] for i in range(0, len(items), size)]


# ---------------------------------------------------------------------------
# 호출 예산·완료 표식 (같은 날 여러 번 실행해도 한도를 넘지 않게)
# ---------------------------------------------------------------------------
def used(conn: sqlite3.Connection, source: str) -> int:
    """오늘(KST) source 호출 수."""
    today = datetime.now(KST).date().isoformat()
    row = conn.execute('SELECT count FROM api_calls WHERE day=? AND source=?', (today, source)).fetchone()
    return row[0] if row else 0


def spend(conn: sqlite3.Connection, source: str, n: int = 1) -> None:
    """오늘 source 호출 수를 n 만큼 올린다."""
    today = datetime.now(KST).date().isoformat()
    conn.execute('INSERT INTO api_calls VALUES (?,?,?) ON CONFLICT(day, source) DO UPDATE SET count=count+?',
                 (today, source, n, n))


def is_done(conn: sqlite3.Connection, stage: str, key: str) -> bool:
    """stage·key 가 이미 끝났는지."""
    return conn.execute('SELECT 1 FROM done WHERE stage=? AND key=?', (stage, key)).fetchone() is not None


def mark_done(conn: sqlite3.Connection, stage: str, key: str, status: str) -> None:
    """stage·key 완료 표식(status: ok / empty / error:<이유>)."""
    conn.execute('INSERT OR REPLACE INTO done VALUES (?,?,?)', (stage, key, status))


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    started_at: str      # 실행 시작 시각(ISO, KST)
    keys_ok: bool        # KRX·DART 키 존재 여부
    stopped: str         # 예산 소진 등으로 멈춘 단계 이름(없으면 계속)
    stats: dict          # 단계별 호출·저장 건수
    summary: dict        # 최종 요약


def keys_node(state: AgentState) -> dict:
    """KRX·DART 키 존재 여부만 확인한다(값은 출력하지 않는다)."""
    keys = {krx_openapi_probe.KEY_NAME: bool(os.getenv(krx_openapi_probe.KEY_NAME)),
            'DART_API_KEY': bool(os.getenv('DART_API_KEY'))}
    print(json.dumps(dict(keys=keys, db=str(DB_PATH.relative_to(ROOT))), ensure_ascii=False))
    return {'keys_ok': all(keys.values()), 'stats': {}}


def route_after_keys(state: AgentState) -> str:
    """분기: 키가 없으면 'missing', 있으면 'run'."""
    return 'run' if state.get('keys_ok') else 'missing'


def missing_node(state: AgentState) -> dict:
    """키 미설정이면 조회하지 않고 이유만 남긴다."""
    return {'summary': dict(status='키 미설정 — 조회하지 않음')}


def krx_node(state: AgentState) -> dict:
    """2015-01-01~어제 달력일마다 KRX 일별매매정보를 받아 저장한다(받은 날은 건너뛴다)."""
    key = os.getenv(krx_openapi_probe.KEY_NAME, '')
    end = datetime.now(KST).date() - timedelta(days=1)
    stats = dict(calls=0, days_with_rows=0, rows=0, errors=0)
    stopped = ''
    with closing(open_db()) as conn:
        done = {r[0] for r in conn.execute('SELECT bas_dd FROM krx_day_done')}
        for day in calendar_days(START, end):
            if day in done:
                continue
            if used(conn, 'krx') >= KRX_DAILY_BUDGET:
                stopped = 'collect_krx_days'
                break
            reply = krx_openapi_probe.call(KRX_PATH, key, day)
            spend(conn, 'krx')
            stats['calls'] += 1
            if not reply.get('ok'):
                stats['errors'] += 1          # 실패한 날은 표식을 남기지 않아 다음 실행에서 다시 받는다
                conn.commit()
                continue
            rows = [r for r in (krx_row(x) for x in reply['data'].get('OutBlock_1') or []) if r]
            conn.executemany('INSERT OR REPLACE INTO krx_daily VALUES (?,?,?,?,?,?,?,?,?,?,?)', rows)
            conn.execute('INSERT OR REPLACE INTO krx_day_done VALUES (?,?)', (day, len(rows)))
            stats['rows'] += len(rows)
            stats['days_with_rows'] += bool(rows)
            if stats['calls'] % 50 == 0:
                conn.commit()
        conn.commit()
    print(json.dumps(dict(stage='krx', **stats, stopped=stopped), ensure_ascii=False))
    return {'stats': {**state.get('stats', {}), 'krx': stats}, 'stopped': stopped}


def route_continue(state: AgentState) -> str:
    """분기: 앞 단계가 예산 소진으로 멈췄으면 'stop', 아니면 'next'."""
    return 'stop' if state.get('stopped') else 'next'


def corp_node(state: AgentState) -> dict:
    """corpCode.xml 로 종목코드 → corp_code 표를 저장하고, KRX 에 나온 종목의 매칭률을 남긴다."""
    from stock_agent import dart_corp_codes
    with closing(open_db()) as conn:
        if not conn.execute('SELECT 1 FROM corp_codes LIMIT 1').fetchone():
            if used(conn, 'dart') >= DART_DAILY_BUDGET:
                return {'stopped': 'collect_corp_codes'}
            payload = dart_corp_codes.fetch_corp_code_zip(os.getenv('DART_API_KEY', ''))
            spend(conn, 'dart')
            if not payload.startswith(b'PK'):
                raise RuntimeError('corpCode.xml 응답이 ZIP 이 아님(인증키·한도 확인 필요)')
            conn.executemany('INSERT OR REPLACE INTO corp_codes VALUES (?,?,?)', parse_corp_table(payload))
            conn.commit()
        listed = {r[0] for r in conn.execute('SELECT DISTINCT isu_cd FROM krx_daily')}
        mapped = {r[0] for r in conn.execute('SELECT stock_code FROM corp_codes')}
    stats = dict(krx_stocks=len(listed), mapped=len(listed & mapped),
                 match_rate=round(len(listed & mapped) / len(listed) * 100, 1) if listed else None)
    print(json.dumps(dict(stage='corp_codes', **stats), ensure_ascii=False))
    return {'stats': {**state.get('stats', {}), 'corp_codes': stats}}


def _targets(conn: sqlite3.Connection) -> list[str]:
    """KRX 에 한 번이라도 나온 유가증권 종목의 corp_code 목록(정렬)."""
    return sorted({r[0] for r in conn.execute(
        'SELECT c.corp_code FROM corp_codes c JOIN (SELECT DISTINCT isu_cd FROM krx_daily) k ON k.isu_cd=c.stock_code')})


def _years() -> list[str]:
    """2015 ~ 올해."""
    return [str(y) for y in range(START.year, datetime.now(KST).year + 1)]


def dart_main_node(state: AgentState) -> dict:
    """연도·보고서마다 100개사씩 fnlttMultiAcnt 를 불러 주요계정을 저장한다."""
    key = os.getenv('DART_API_KEY', '')
    stats = dict(calls=0, rows=0, empty=0)
    with closing(open_db()) as conn:
        corps = _targets(conn)
        by_stock = {r[0]: r[1] for r in conn.execute('SELECT stock_code, corp_code FROM corp_codes')}
        for year in _years():
            for reprt in REPORTS:
                for i, chunk in enumerate(batches(corps, MULTI_BATCH)):
                    tag = f'{year}:{reprt}:{i}:{chunk[0]}'
                    if is_done(conn, 'main', tag):
                        continue
                    if used(conn, 'dart') >= DART_DAILY_BUDGET:
                        conn.commit()
                        print(json.dumps(dict(stage='dart_main', **stats, stopped=True), ensure_ascii=False))
                        return {'stats': {**state.get('stats', {}), 'dart_main': stats},
                                'stopped': 'collect_dart_main'}
                    data = scorer.dart('fnlttMultiAcnt.json', dict(crtfc_key=key, corp_code=','.join(chunk),
                                                                   bsns_year=year, reprt_code=reprt))
                    spend(conn, 'dart')
                    stats['calls'] += 1
                    status = data.get('status')
                    if status == '000':
                        rows = main_rows(data.get('list'), by_stock, year, reprt)
                        conn.executemany('INSERT OR REPLACE INTO dart_main VALUES (?,?,?,?,?,?,?,?,?)', rows)
                        stats['rows'] += len(rows)
                        mark_done(conn, 'main', tag, 'ok')
                    elif status == '013':            # 조회된 데이터 없음(아직 미공시 등)
                        stats['empty'] += 1
                        mark_done(conn, 'main', tag, 'empty')
                    # 그 밖의 상태(한도 초과 020 등)는 표식 없이 다음 실행에서 다시 받는다
                    if stats['calls'] % 20 == 0:
                        conn.commit()
        conn.commit()
    print(json.dumps(dict(stage='dart_main', **stats), ensure_ascii=False))
    return {'stats': {**state.get('stats', {}), 'dart_main': stats}}


def dart_cashflow_node(state: AgentState) -> dict:
    """주요계정이 있는 회사·보고서마다 fnlttSinglAcntAll 로 영업활동현금흐름(연결 우선)을 저장한다."""
    key = os.getenv('DART_API_KEY', '')
    stats = dict(calls=0, saved=0, missing=0)
    with closing(open_db()) as conn:
        todo = conn.execute('SELECT DISTINCT corp_code, bsns_year, reprt_code FROM dart_main '
                            'ORDER BY bsns_year, reprt_code, corp_code').fetchall()
        for corp, year, reprt in todo:
            tag = f'{corp}:{year}:{reprt}'
            if is_done(conn, 'cashflow', tag):
                continue
            if used(conn, 'dart') >= DART_DAILY_BUDGET:
                conn.commit()
                print(json.dumps(dict(stage='dart_cashflow', **stats, stopped=True), ensure_ascii=False))
                return {'stats': {**state.get('stats', {}), 'dart_cashflow': stats},
                        'stopped': 'collect_dart_cashflow'}
            value = None
            for fs_div in ('CFS', 'OFS'):        # 연결이 없으면 별도
                data = scorer.dart('fnlttSinglAcntAll.json', dict(crtfc_key=key, corp_code=corp, bsns_year=year,
                                                                  reprt_code=reprt, fs_div=fs_div))
                spend(conn, 'dart')
                stats['calls'] += 1
                if data.get('status') not in ('000', '013'):
                    break                         # 한도 등 오류: 표식 없이 다음 실행에서 다시
                value = cashflow_value(data.get('list'))
                if value is not None:
                    break
            if data.get('status') not in ('000', '013'):
                continue
            if value is None:
                stats['missing'] += 1
            else:
                conn.execute('INSERT OR REPLACE INTO dart_cashflow VALUES (?,?,?,?)', (corp, year, reprt, value))
                stats['saved'] += 1
            mark_done(conn, 'cashflow', tag, 'ok' if value is not None else 'empty')
            if stats['calls'] % 50 == 0:
                conn.commit()
        conn.commit()
    print(json.dumps(dict(stage='dart_cashflow', **stats), ensure_ascii=False))
    return {'stats': {**state.get('stats', {}), 'dart_cashflow': stats}}


def dart_dividend_node(state: AgentState) -> dict:
    """회사·연도마다 사업보고서(11011) 배당(alotMatter) 보통주 주당 현금배당금을 저장한다."""
    key = os.getenv('DART_API_KEY', '')
    stats = dict(calls=0, saved=0, missing=0)
    stopped = ''
    with closing(open_db()) as conn:
        todo = conn.execute("SELECT DISTINCT corp_code, bsns_year FROM dart_main WHERE reprt_code='11011' "
                            'ORDER BY bsns_year, corp_code').fetchall()
        for corp, year in todo:
            tag = f'{corp}:{year}'
            if is_done(conn, 'dividend', tag):
                continue
            if used(conn, 'dart') >= DART_DAILY_BUDGET:
                stopped = 'collect_dart_dividend'
                break
            data = scorer.dart('alotMatter.json', dict(crtfc_key=key, corp_code=corp, bsns_year=year,
                                                       reprt_code='11011'))
            spend(conn, 'dart')
            stats['calls'] += 1
            if data.get('status') not in ('000', '013'):
                continue
            value = dividend_value(data.get('list'))
            if value is None:
                stats['missing'] += 1
            else:
                conn.execute('INSERT OR REPLACE INTO dart_dividend VALUES (?,?,?)', (corp, year, value))
                stats['saved'] += 1
            mark_done(conn, 'dividend', tag, 'ok' if value is not None else 'empty')
            if stats['calls'] % 50 == 0:
                conn.commit()
        conn.commit()
    print(json.dumps(dict(stage='dart_dividend', **stats, stopped=stopped), ensure_ascii=False))
    return {'stats': {**state.get('stats', {}), 'dart_dividend': stats}, 'stopped': stopped}


def summarize_node(state: AgentState) -> dict:
    """캐시 DB 의 테이블별 건수와 멈춘 단계를 요약한다."""
    with closing(open_db()) as conn:
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
                  for t in ('krx_daily', 'krx_day_done', 'corp_codes', 'dart_main', 'dart_cashflow', 'dart_dividend')}
        calls = dict(krx=used(conn, 'krx'), dart=used(conn, 'dart'))
        span = conn.execute('SELECT MIN(bas_dd), MAX(bas_dd) FROM krx_daily').fetchone()
    status = f"예산 소진({state['stopped']}) — 내일 다시 실행하면 이어서 수집" if state.get('stopped') else '수집 완료'
    summary = dict(status=status, counts=counts, krx_span=span, calls_today=calls, stats=state.get('stats'))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    out = STATE_DIR / f"summary_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False))
    return {'summary': summary}


# 키 확인 → (키 없음 | KRX → 고유번호 → 주요계정 → 현금흐름 → 배당 → 요약, 예산 소진 시 요약으로) 분기한다.
def build_app(conn):
    """수집 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기:
      check_keys 뒤           — 키가 없으면 이유만 남기고 종료.
      collect_krx_days 뒤 등  — 예산을 다 썼으면 summarize 로 바로 가고, 아니면 다음 단계.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_keys', keys_node)
    workflow.add_node('report_missing_keys', missing_node)
    workflow.add_node('collect_krx_days', krx_node)
    workflow.add_node('collect_corp_codes', corp_node)
    workflow.add_node('collect_dart_main', dart_main_node)
    workflow.add_node('collect_dart_cashflow', dart_cashflow_node)
    workflow.add_node('collect_dart_dividend', dart_dividend_node)
    workflow.add_node('summarize', summarize_node)
    workflow.set_entry_point('check_keys')
    workflow.add_conditional_edges('check_keys', route_after_keys,
                                   {'missing': 'report_missing_keys', 'run': 'collect_krx_days'})
    workflow.add_edge('report_missing_keys', END)
    workflow.add_conditional_edges('collect_krx_days', route_continue,
                                   {'stop': 'summarize', 'next': 'collect_corp_codes'})
    workflow.add_conditional_edges('collect_corp_codes', route_continue,
                                   {'stop': 'summarize', 'next': 'collect_dart_main'})
    workflow.add_conditional_edges('collect_dart_main', route_continue,
                                   {'stop': 'summarize', 'next': 'collect_dart_cashflow'})
    workflow.add_conditional_edges('collect_dart_cashflow', route_continue,
                                   {'stop': 'summarize', 'next': 'collect_dart_dividend'})
    workflow.add_edge('collect_dart_dividend', 'summarize')
    workflow.add_edge('summarize', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> dict:
    """그래프를 한 번 실행한다. 실행마다 새 thread_id(진행 상황은 캐시 DB 의 done 표식으로 이어진다)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = {'configurable': {'thread_id': f'collect-{uuid4()}'}}
    with closing(sqlite3.connect(STATE_DIR / 'checkpoints.sqlite', check_same_thread=False)) as conn:
        result = build_app(conn).invoke({'started_at': datetime.now(KST).isoformat()}, config)
    return result.get('summary') or {}


if __name__ == '__main__':
    main()
