# =============================================================================
# File Name   : stock_agent/score_korea20_agent.py
# Purpose     : 한국 후보 20종목을 DART·KIS 1차 자료로 100점 채점하고 KRX 공식 종가로 대조하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-07
# Description : 조회 전용(쓰기·발송·DB 없음). 결과는 JSON 한 줄씩 출력하고 main() 이 목록으로 돌려준다.
#               korea_daily_report_agent · stock_orchestrator_agent · score_backtest_korea20_agent 가 재사용한다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261207 | CLAUDE | score_korea20.py 최초 작성(7항목 100점 + 항목별 근거 출력)
# 20261208 | CLAUDE | LangGraph 그래프로 전환, 파일명 score_korea20.py → score_korea20_agent.py
# 20261209 | CLAUDE | 폴더명 오타 stack_agent → stock_agent (경로·import 만 변경)
# 20261210 | -      | KRX 공식 Open API 이용 승인(유가증권 일별매매정보·종목기본정보·KOSPI 시리즈 일별시세)
# 20261213 | CLAUDE | krx_lookup_status 추가: KRX 응답 0건(08:00 갱신 전)과 '종목 자료 없음' 구분.
#                     주석 현행화(KRX 승인 반영).
# =============================================================================
"""한국 후보 20종목 100점 채점 에이전트 + 항목별 근거 출력 (조회 전용).

LangGraph 그래프로 동작한다. 노드 구성과 체크포인트는 파일 아래쪽
'LangGraph 에이전트' 구역에 적어 두었다. 쓰기·발송·DB 작업은 전혀 없다.

점수 구성 — global_stock_agent.LIMITS 와 score_rules() 의 구간 기준을 그대로 재사용한다.
  수요 15 · 이익 20 · 가치 20 · 재무 15 · 환원 10 · 상대강도 10 · 매수시점 10 = 100점
  + 사용자 지정 특별점수: 1주 매수금액 5점(global_stock_agent.price_score 재사용)

자료 출처 (전부 1차 출처. LLM 검색을 쓰지 않는다)
  - DART fnlttSinglAcnt.json         : 매출액·영업이익 당기/전기 누계  → 수요·이익
  - DART fnlttSinglAcntAll.json      : 영업활동현금흐름                → 재무
  - DART alotMatter.json             : 주당 현금배당금(2025 사업보고서) → 환원
  - KIS inquire-daily-itemchartprice : 일봉                            → 상대강도·매수시점
  - KIS inquire-price                : PER·PBR                        → 가치
  - KIS inquire-component-stock-price: KODEX200(069500) 구성종목       → 가치 비교 모집단
  - KRX 공식 Open API stk_bydd_trd   : 유가증권 일별매매정보 종가(KRX_AUTH_KEY) → krx_check(KIS 종가 대조, 채점에는 미사용)
    · 전 영업일 자료는 다음 영업일 08:00 에 갱신된다. 그 전에 돌면 'KRX 미발표(전 영업일 자료는 08:00 갱신)'.
    · 승인 기간: 일별매매정보·KOSPI 시리즈 2027-01-09 까지(갱신 신청 필요), 종목기본정보 2027-12-09 까지.

★ 가치 지표의 한계 (반드시 함께 읽을 것)
  - score_rules 의 가치 지표 정의는 '동종(업종) 중앙값 대비 할인율'이다.
  - 업종 중앙값은 상장사 전수 조사가 필요해(약 5,000회 호출) 오늘 범위에서 불가능하다.
  - KOSPI200 전체 목록은 아직 쓰지 않는다. KIS 는 상위 30종목만 준다.
    KRX 공식 Open API 는 2026-12-10 승인됐지만(2026-12-07 에는 401), '지수 구성종목' 서비스 자체가 없어
    유가증권 일별매매정보의 시가총액 상위 200종목으로 대신해야 한다(아래 TODO).
  - 그래서 2026-12-07 사용자 승인에 따라 **KODEX200 상위 30종목 중앙값**을 임시 기준으로 쓴다.
    대형주에 치우친 모집단이므로 '싸다/비싸다'는 대형주 대비 상대 평가로만 읽어야 한다.
  - ✅2026-12-13 모집단 교체 완료: KIS 연속조회로도 30종목만 온다는 것을 확인했고(kis_kospi200_continuation_probe.py),
    stk_bydd_trd 의 시가총액(MKTCAP)으로 **시가총액 상위 200종목**(보통주, 스팩·리츠 제외)을 모집단으로 쓴다.
    KRX 조회가 실패하면 예전 KODEX200 상위 30종목으로 대신하고 fallback_reason 을 남긴다. 여전히 업종 중앙값은 아니다.
  - 금융(105560/055550/086790)은 PBR, 그 외는 PER 로 비교한다. 다만 PBR 중앙값도 같은
    30종목 전체에서 구하므로 순수 금융 동종 비교가 아니다. 이 점을 출력에도 남긴다.

★ 하드 제외(pick-stocks 스킬 2-2) 미적용 — 이 스크립트의 가장 큰 한계
  - 이 스크립트는 7개 항목의 점수만 계산하고 하드 제외 판정을 전혀 하지 않는다.
  - 확인하지 않은 항목: 계속기업 불확실성, 거래정지, 중대한 감사의견 한정·거절, 미해소 상장폐지 위험,
    최근 3개 연도 연속 잉여현금흐름(FCF) 음수, 투자 기간 내 차환 위험을 만드는 순부채·이자보상배율,
    특별배당으로 가린 배당 삭감, 차입으로 충당한 배당, FCF 로 뒷받침되지 않는 배당.
  - 스킬 2-2 는 "점수가 하드 제외를 뒤집지 못한다"고 규정한다. 그러므로 여기서 70점을 넘겼다는 것은
    '매수해도 되는 종목'이라는 뜻이 아니다. 실제 매수 전에 위 항목을 DART 감사보고서·현금흐름표로
    반드시 따로 확인해야 한다.
  - ★TODO(하드 제외 구현): 감사의견·FCF 3개 연도·순부채·이자보상배율을 DART 에서 받아
    global_stock_agent.accept() 와 같은 탈락 판정을 넣을 것.
    그 전까지 이 결과는 '점수 상위 후보'일 뿐 '선정'이 아니다.

안전 원칙
  - 조회만 한다. 쓰기·발송·DB 작업이 없다. 주문 API 는 허용 경로에 아예 없다.
  - 모든 키는 메모리에만 두고 존재 여부(True/False)만 출력한다.
  - 구하지 못한 값은 None(미확인)으로 두고 0점 처리하며 숫자를 지어내지 않는다.
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import sys
import time
import urllib.parse
import urllib.request
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
DART_BASE = 'https://opendart.fss.or.kr/api'
KEY_NAMES = (config.STOCK_ANALYSIS['kis_app_key_env'],
             config.STOCK_ANALYSIS['kis_app_secret_env'], 'DART_API_KEY')

# .env → 보호 secrets 파일 순서로 필요한 키 이름만 환경변수에 올린다(기존 값은 덮지 않는다).
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    for name in KEY_NAMES:
        # DART reads its credential from the configured protected file or service environment.
        if name == 'DART_API_KEY':
            if filename == Path(config.SPS_MCP_WORKER_SECRETS_FILE) and name in values:
                os.environ[name] = (values[name] or '').strip()
            continue
        if not os.getenv(name) and values.get(name):
            os.environ[name] = values[name]

from harness.stock_analysis import KisMarketData, parse_bars, SETTINGS  # noqa: E402
from stock_agent import krx_openapi_probe  # noqa: E402
from stock_agent.global_stock_agent import LIMITS, price_score, score_rules  # noqa: E402

TARGET_BARS = 70            # 63거래일 상대강도 + 직전20일 지표 + 여유
BENCH = '069500'            # 지수 API 는 허용 경로가 아니라 지수 추종 ETF 로 대신한다.
YEAR, REPRT = '2026', '11014'           # 2026년 3분기보고서(20종목 전부 제출 확인됨)
DIV_YEAR, DIV_REPRT = '2025', '11011'   # 배당은 직전 사업보고서 기준

# dart_corp_codes.py 조회 결과(2026-12-07). 추측값이 아니다.
TARGETS = [
    ('005930', '삼성전자', '00126380', False), ('000660', 'SK하이닉스', '00164779', False),
    ('373220', 'LG에너지솔루션', '01515323', False), ('207940', '삼성바이오로직스', '00877059', False),
    ('005380', '현대차', '00164742', False), ('000270', '기아', '00106641', False),
    ('105560', 'KB금융', '00688996', True), ('055550', '신한지주', '00382199', True),
    ('012450', '한화에어로스페이스', '00126566', False), ('329180', 'HD현대중공업', '01390344', False),
    ('034020', '두산에너빌리티', '00159616', False), ('035420', 'NAVER', '00266961', False),
    ('068270', '셀트리온', '00413046', False), ('042660', '한화오션', '00111704', False),
    ('267260', 'HD현대일렉트릭', '01205851', False), ('010120', 'LS일렉트릭', '00105855', False),
    ('086790', '하나금융지주', '00547583', True), ('015760', '한국전력', '00159193', False),
    ('032640', 'LG유플러스', '00231363', False), ('271560', '오리온', '01238169', False),
]

REVENUE_NAMES = ('매출액', '영업수익', '수익(매출액)')
OPERATING_NAMES = ('영업이익', '영업이익(손실)')
CASHFLOW_NAMES = ('영업활동현금흐름', '영업활동으로인한현금흐름')
SOURCE = {
    'demand': 'DART fnlttSinglAcnt.json 매출액 당기/전기 누계',
    'profit': 'DART fnlttSinglAcnt.json 영업이익 당기/전기 누계',
    'value': 'KIS inquire-price PER/PBR + KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사) 중앙값(업종 중앙값 아님)',   # pool_node 가 실제 모집단 이름으로 덮어쓴다
    'finance': 'DART fnlttSinglAcntAll.json 영업활동현금흐름 ÷ 매출액',
    'payout': 'DART alotMatter.json 주당 현금배당금 ÷ KIS 종가',
    'relative': 'KIS 일봉 63거래일 종목수익률 − 069500 수익률',
    'entry': 'KIS 일봉 min(종가/직전20일고점, 거래량/직전20일평균)',
}


def number(text):
    """금액 문자열을 수치로 바꾼다. 비어 있거나 '-'면 None(미확인)."""
    if text is None:
        return None
    cleaned = str(text).replace(',', '').strip()
    if cleaned in ('', '-'):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def dart(path: str, params: dict) -> dict:
    """DART 조회 1회. 인증키가 쿼리에 들어가므로 예외 메시지에 URL 을 넣지 않는다."""
    time.sleep(0.25)
    url = f'{DART_BASE}/{path}?' + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except Exception as exc:
        return {'status': 'EXC', 'message': type(exc).__name__}


def kis_get(client: KisMarketData, route: str, params: dict, tr_id: str) -> dict:
    """허용된 조회 전용 경로만 호출한다(주문 경로는 화이트리스트에 없다)."""
    if (route, tr_id) not in SETTINGS['kis_routes'].values():
        raise ValueError('조회 전용 시세 경로만 허용합니다')
    if not client.token:
        client._token()
    url = SETTINGS['kis_base_url'] + route + '?' + urllib.parse.urlencode(params)
    headers = dict(authorization='Bearer ' + client.token, appkey=client.app_key,
                   appsecret=client.app_secret, tr_id=tr_id, custtype='P')
    data = client._io(urllib.request.Request(url, headers=headers, method='GET'))
    if data.get('rt_cd') != '0':
        raise RuntimeError(f"KIS 오류 {data.get('msg_cd')}")
    return data


def fetch_price_info(client: KisMarketData, symbol: str) -> dict:
    """현재가 API 에서 PER·PBR 을 읽는다. 숫자로 못 바꾸면 None(미확인)."""
    route, tr_id = SETTINGS['kis_routes']['KR_PRICE']
    output = kis_get(client, route, dict(FID_COND_MRKT_DIV_CODE='J',
                                         FID_INPUT_ISCD=symbol), tr_id).get('output') or {}
    return dict(per=number(output.get('per')), pbr=number(output.get('pbr')))


def fetch_bars(client: KisMarketData, symbol: str) -> list[dict]:
    """완료 일봉을 TARGET_BARS 개까지 모은다. 당일 장중 봉을 피해 종료일을 어제로 고정한다."""
    route, tr_id = SETTINGS['kis_routes']['KR']
    end = datetime.now(KST).date() - timedelta(days=1)
    rows: list[dict] = []
    for _ in range(4):
        params = dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=symbol,
                      FID_INPUT_DATE_1=(end - timedelta(days=180)).strftime('%Y%m%d'),
                      FID_INPUT_DATE_2=end.strftime('%Y%m%d'),
                      FID_PERIOD_DIV_CODE='D', FID_ORG_ADJ_PRC='0')
        page = [r for r in kis_get(client, route, params, tr_id).get('output2', [])
                if r and r.get('stck_bsop_date')]
        if not page:
            break
        rows.extend(page)
        parsed = parse_bars(rows, 'KR')
        if len(parsed) >= TARGET_BARS:
            return parsed[-TARGET_BARS:]
        new_end = date.fromisoformat(parsed[0]['date']) - timedelta(days=1)
        if new_end >= end:
            break
        end = new_end
    return parse_bars(rows, 'KR')


def build_value_pool(client: KisMarketData) -> dict:
    """KODEX200 구성종목(상위 30)의 PER·PBR 중앙값을 구한다.

    - ETF 구성종목시세 API 는 상위 30종목만 돌려준다(2026-12-07 확인). 이것이 임시 모집단이다.
    - PER/PBR 은 구성종목시세 응답에 없으므로 종목마다 현재가 API 를 한 번씩 더 부른다.
    - 0 이하이거나 조회 실패한 값은 중앙값 계산에서 제외한다(지어내지 않는다).
    """
    route, tr_id = SETTINGS['kis_routes']['ETF_COMPONENTS']
    params = dict(FID_COND_MRKT_DIV_CODE='J', FID_COND_SCR_DIV_CODE='11216',
                  FID_INPUT_ISCD=BENCH)
    rows = kis_get(client, route, params, tr_id).get('output2') or []

    members, pers, pbrs = [], [], []
    for row in rows:
        code = (row.get('stck_shrn_iscd') or '').strip()
        if not code:
            continue
        try:
            info = fetch_price_info(client, code)
        except Exception:
            continue
        members.append(dict(code=code, name=(row.get('hts_kor_isnm') or '').strip(),
                            per=info['per'], pbr=info['pbr']))
        if info['per'] and info['per'] > 0:
            pers.append(info['per'])
        if info['pbr'] and info['pbr'] > 0:
            pbrs.append(info['pbr'])
    return dict(members=members,
                per_median=statistics.median(pers) if pers else None, per_samples=len(pers),
                pbr_median=statistics.median(pbrs) if pbrs else None, pbr_samples=len(pbrs))



# ---------------------------------------------------------------------------
# 2026-12-13 추가: KRX 시가총액 상위 200종목 모집단 (KOSPI200 근사)
# ---------------------------------------------------------------------------
KRX_POOL_LABEL = 'KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사)'   # 새 기본 모집단 이름
KIS_POOL_LABEL = 'KODEX200 상위 30종목'                               # KRX 실패 시 대체 모집단 이름
KRX_POOL_SIZE = 200
KRX_POOL_MIN = 150          # 이보다 적게 모이면 모집단으로 쓰지 않고 대체한다
POOL_EXCLUDE_WORDS = ('스팩', '리츠')   # 지수 편입 대상이 아닌 종목 유형(KOSPI200 은 보통주 중심)


def krx_top_by_mktcap(rows: list, bas_dd: str, size: int = KRX_POOL_SIZE) -> list[tuple]:
    """KRX stk_bydd_trd 행에서 그날(bas_dd) 보통주(6자리, 끝자리 0)만 골라 시가총액 큰 순서로 size 개를 돌려준다.

    - 우선주(끝자리 0 이 아님), 스팩·리츠는 뺀다. 시가총액이 없거나 0 이하인 행도 뺀다(지어내지 않음).
    - 반환: [(종목코드, 종목명, 시가총액), ...]
    """
    picked = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get('BAS_DD') != bas_dd:
            continue
        code = str(row.get('ISU_CD') or '').strip()
        name = str(row.get('ISU_NM') or '').strip()
        cap = number(row.get('MKTCAP'))
        if len(code) != 6 or not code.isdigit() or not code.endswith('0'):
            continue
        if any(word in name for word in POOL_EXCLUDE_WORDS) or not cap or cap <= 0:
            continue
        picked.append((code, name, cap))
    picked.sort(key=lambda item: item[2], reverse=True)
    return picked[:size]


def build_value_pool_krx200(client: KisMarketData, krx_key: str, bas_dd: str) -> dict:
    """KRX 시가총액 상위 200종목의 PER·PBR 중앙값을 구한다(종목별 PER·PBR 은 KIS 현재가 API).

    - KRX 조회 실패·행 부족이면 ValueError 를 올려 pool_node 가 기존 30종목 모집단으로 대신하게 한다.
    - 0 이하이거나 조회 실패한 PER·PBR 은 중앙값에서 뺀다(지어내지 않는다).
    """
    reply = krx_openapi_probe.call('/svc/apis/sto/stk_bydd_trd', krx_key, bas_dd)
    data = reply.get('data')
    rows = data.get('OutBlock_1') if isinstance(data, dict) else None
    if not reply.get('ok') or not isinstance(rows, list):
        raise ValueError(f"KRX 조회 실패({reply.get('status') or reply.get('error') or '응답 형식'})")
    top = krx_top_by_mktcap(rows, bas_dd)
    if len(top) < KRX_POOL_MIN:
        raise ValueError(f'KRX 시가총액 행 부족({len(top)}개, 미발표일 수 있음)')
    members, pers, pbrs = [], [], []
    for code, name, cap in top:
        time.sleep(0.06)                                   # KIS 초당 호출 제한 여유
        try:
            info = fetch_price_info(client, code)
        except Exception:
            continue
        members.append(dict(code=code, name=name, per=info['per'], pbr=info['pbr']))
        if info['per'] and info['per'] > 0:
            pers.append(info['per'])
        if info['pbr'] and info['pbr'] > 0:
            pbrs.append(info['pbr'])
    return dict(members=members, label=KRX_POOL_LABEL, source_day=bas_dd,
                per_median=statistics.median(pers) if pers else None, per_samples=len(pers),
                pbr_median=statistics.median(pbrs) if pbrs else None, pbr_samples=len(pbrs))


def collect(client: KisMarketData, key: str, stock: str, corp: str) -> dict:
    """한 종목의 원자료를 모은다. 실패한 항목은 None 으로 남긴다."""
    out: dict = {}
    main = dart('fnlttSinglAcnt.json', dict(crtfc_key=key, corp_code=corp,
                                            bsns_year=YEAR, reprt_code=REPRT, fs_div='CFS'))
    for row in main.get('list') or []:
        name = (row.get('account_nm') or '').strip()
        this = number(row.get('thstrm_add_amount')) or number(row.get('thstrm_amount'))
        prev = number(row.get('frmtrm_add_amount')) or number(row.get('frmtrm_amount'))
        if name in REVENUE_NAMES and 'revenue' not in out:
            out['revenue'] = (this, prev)
        elif name in OPERATING_NAMES and 'operating' not in out:
            out['operating'] = (this, prev)

    allacc = dart('fnlttSinglAcntAll.json', dict(crtfc_key=key, corp_code=corp, bsns_year=YEAR,
                                                 reprt_code=REPRT, fs_div='CFS'))
    for row in allacc.get('list') or []:
        name = (row.get('account_nm') or '').strip().replace(' ', '')
        if name in CASHFLOW_NAMES:
            out['cashflow'] = number(row.get('thstrm_amount'))
            break

    # 배당: '주당 현금배당금' 행 중 가장 큰 값(우선주 표기 혼재 대비). 없으면 None.
    alot = dart('alotMatter.json', dict(crtfc_key=key, corp_code=corp,
                                        bsns_year=DIV_YEAR, reprt_code=DIV_REPRT))
    dividends = [number(row.get('thstrm')) for row in (alot.get('list') or [])
                 if '주당' in (row.get('se') or '') and '현금배당금' in (row.get('se') or '')]
    dividends = [d for d in dividends if d]
    out['dividend_per_share'] = max(dividends) if dividends else None

    out['bars'] = fetch_bars(client, stock)
    info = fetch_price_info(client, stock)
    out['per'], out['pbr'] = info['per'], info['pbr']
    return out


def growth(pair) -> float | None:
    """전년동기 증가율(%). 전기가 0 이하이면 비교 불가로 None(미확인)."""
    if not pair:
        return None
    this, prev = pair
    if this is None or prev is None or prev <= 0:
        return None
    return 100.0 * (this - prev) / prev


def points(value, cuts, cap) -> int:
    """구간 하한을 넘은 개수(0~5)로 만점을 5등분한다(score_facts 와 같은 계산)."""
    if value is None:
        return 0
    return cap * sum(value >= cut for cut in cuts) // 5


# ---------------------------------------------------------------------------
# LangGraph 에이전트 (2026-12-08 사용자 요청)
# ---------------------------------------------------------------------------
# 왜 그래프로 바꾸나:
#   채점은 외부 조회가 길다. 벤치마크 일봉 1회 + 모집단 30종목 현재가 30회 +
#   종목별 DART 3회·KIS 2회 × 20종목이라 1분 넘게 걸린다. 단계를 노드로 나누면
#   어느 단계에서 끊겼는지 체크포인트에 남고, 같은 thread_id 로 다시 부르면
#   이미 끝난 조회를 건너뛴다.
#   stock_agent/global_stock_agent.py 의 그래프 규약(StateGraph·set_entry_point·
#   add_edge·SqliteSaver)을 그대로 따른다.
class AgentState(TypedDict, total=False):
    started_at: str   # 실행 시작 시각(ISO). 노드 사이에서 같은 시각을 쓴다.
    bench: list       # BENCH(069500) 일봉. 상대강도의 시장 수익률 기준
    pool: dict        # 가치 비교 모집단(KODEX200 상위 30)의 PER·PBR 중앙값
    raw: dict         # 종목코드 → 원자료(DART 3건 + KIS 일봉·현재가)
    results: list     # 채점 결과. main() 이 이 값을 그대로 돌려준다


# 프로세스 안에서 공유하는 KIS 클라이언트. 노드마다 새로 만들지 않는다.
_KIS_CLIENT: KisMarketData | None = None


def _client() -> KisMarketData:
    """KIS 클라이언트를 한 프로세스에서 하나만 만들어 돌려준다.

    왜 상태에 담지 않나:
        KisMarketData 는 토큰을 들고 있어 JSON 직렬화가 안 되므로 체크포인트에
        넣을 수 없다. 그래서 상태에는 조회 결과만 담는다.
    왜 노드마다 새로 만들면 안 되나:
        KIS 는 접근토큰 발급 횟수를 제한한다. 노드마다 새 클라이언트를 만들면
        두 번째 노드에서 토큰을 다시 발급받다가 거절돼
        '한국투자 API 연결/응답 실패' 로 끊긴다(2026-12-08 실행에서 확인).
        그래서 모듈 수준에 하나를 두고 모든 노드가 같은 토큰을 쓴다.
    """
    global _KIS_CLIENT
    if _KIS_CLIENT is None:
        _KIS_CLIENT = KisMarketData()
    return _KIS_CLIENT


# 실행 조건과 인증키 존재 여부만 먼저 찍는다. 키 값은 절대 출력하지 않는다.
def keys_node(state: AgentState) -> dict:
    """인증키 존재 여부(True/False)와 보고 기준을 출력한다. 상태는 바꾸지 않는다."""
    print(json.dumps(dict(keys={n: bool(os.getenv(n)) for n in KEY_NAMES},
                          run_at_kst=datetime.fromisoformat(state['started_at'])
                          .strftime('%Y-%m-%d %H:%M:%S'),
                          report=f'DART {YEAR} reprt {REPRT}(3분기보고서, 연결) / 배당 {DIV_YEAR} 사업보고서',
                          pass_line='100점 만점 70점'), ensure_ascii=False))
    return {}


# 상대강도 계산에 쓸 시장 기준 일봉을 모은다.
def bench_node(state: AgentState) -> dict:
    """BENCH 일봉을 모아 상태에 넣는다. 지수 API 는 허용 경로가 아니라 ETF 로 대신한다."""
    bench = fetch_bars(_client(), BENCH)
    print(json.dumps(dict(benchmark=BENCH, bars=len(bench),
                          last_date=bench[-1]['date'] if bench else None), ensure_ascii=False))
    return {'bench': bench}


# 가치 20점의 비교 모집단을 만든다. 업종 중앙값이 아니라는 한계를 함께 찍는다.
def pool_node(state: AgentState) -> dict:
    """가치 비교 모집단의 PER·PBR 중앙값을 구해 상태에 넣는다(2026-12-13 교체).

    1순위: KRX 시가총액 상위 200종목(기준일 = KODEX200 일봉 마지막 날).
    대체: KRX 키 없음·조회 실패·행 부족이면 예전 KODEX200 상위 30종목으로 하고 fallback_reason 을 남긴다.
    근거 출처(SOURCE['value'])를 실제로 쓴 모집단 이름으로 바꿔, 메일·DB 근거에 그대로 찍히게 한다.
    """
    client = _client()
    bench = state.get('bench') or []
    day = bench[-1]['date'].replace('-', '') if bench else None
    krx_key = os.getenv(krx_openapi_probe.KEY_NAME)
    pool, reason = None, None
    if day and krx_key:
        try:
            pool = build_value_pool_krx200(client, krx_key, day)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    else:
        reason = 'KRX 키 또는 기준일 없음'
    if pool is None:
        pool = build_value_pool(client)
        pool.update(label=KIS_POOL_LABEL, fallback_reason=reason)
    SOURCE['value'] = f"KIS inquire-price PER/PBR + {pool['label']} 중앙값(업종 중앙값 아님)"
    print(json.dumps(dict(value_pool=pool['label'], source_day=pool.get('source_day'),
                          fallback_reason=pool.get('fallback_reason'),
                          members=len(pool['members']),
                          per_median=pool['per_median'], per_samples=pool['per_samples'],
                          pbr_median=pool['pbr_median'], pbr_samples=pool['pbr_samples'],
                          caveat='업종 중앙값이 아님. 대형주 중심 모집단이라 상대 평가로만 해석할 것'),
                     ensure_ascii=False))
    return {'pool': pool}


# 20종목 원자료를 모은다. 가장 오래 걸리는 노드이므로 따로 둔다.
def krx_closes(rows: list, bas_dd: str) -> dict:
    """요청 거래일과 코드가 확인되고 종가가 양수인 KRX 행만 대조에 사용한다."""
    closes = {}
    for row in rows:
        if not isinstance(row, dict) or row.get('BAS_DD') != bas_dd:
            continue
        price = number(row.get('TDD_CLSPRC'))
        code = row.get('ISU_CD')
        if code and price and price > 0:
            closes[code] = price
    return closes


def krx_lookup_status(rows: list) -> str:
    """KRX 응답 행이 있는데 종목이 없는 경우와, 행 자체가 0건인 경우를 구분한다 (2026-12-13).

    - KRX 공식 Open API 는 전 영업일 자료를 다음 영업일 08:00 에 갱신한다.
      예약 작업이 07:13 에 돌면 행이 0건으로 와서 예전에는 '자료 없음'으로만 보였다.
    - 행 0건이면 미발표로, 행은 있는데 대상 종목이 없으면 기존 문구를 그대로 쓴다.
    """
    if not rows:
        return 'KRX 미발표(전 영업일 자료는 08:00 갱신)'
    return '해당 거래일·종목 자료 없음'


def collect_node(state: AgentState) -> dict:
    """종목별 DART·KIS 원자료를 모은다. 한 종목이 실패해도 나머지는 계속 모은다."""
    client = _client()
    key = os.getenv('DART_API_KEY', '')
    raw: dict[str, dict] = {}
    for stock, name, corp, is_fin in TARGETS:
        try:
            raw[stock] = collect(client, key, stock, corp)
        except Exception as exc:
            # 실패 종목은 error 만 남긴다. 숫자를 지어내지 않는다.
            raw[stock] = {'error': type(exc).__name__}
    # 같은 거래일은 한 번만 조회한다. KRX 미발표·키 누락·조회 실패를 구분한다.
    daily = {}
    krx_key = os.getenv(krx_openapi_probe.KEY_NAME)
    for stock, item in raw.items():
        if not item.get('bars'):
            continue
        last = item['bars'][-1]
        day = last['date'].replace('-', '')
        if day not in daily:
            prices, status = {}, '키 미설정'
            if krx_key:
                reply = krx_openapi_probe.call('/svc/apis/sto/stk_bydd_trd', krx_key, day)
                data = reply.get('data')
                rows = data.get('OutBlock_1') if isinstance(data, dict) else None
                if reply.get('ok') and isinstance(rows, list):
                    prices = krx_closes(rows, day)
                    status = krx_lookup_status(rows)  # 행 0건(08:00 갱신 전)과 종목 없음을 구분
                else:
                    status = f"조회 실패 ({reply.get('status') or reply.get('error') or '응답 형식'})"
            daily[day] = prices, status
        prices, status = daily[day]
        close = prices.get(stock)
        if close is not None:
            status = '일치' if close == last['close'] else '차이 있음'
        item['krx_check'] = dict(date=last['date'], close=close, status=status)
    return {'raw': raw}


# 모은 원자료로 7항목을 채점하고 항목별 근거를 출력한다. 외부 조회가 없다.
def score_node(state: AgentState) -> dict:
    """score_rules 의 구간 기준으로 채점하고 결과 목록을 상태에 넣는다."""
    bench, pool, raw = state['bench'], state['pool'], state['raw']
    per_med, pbr_med = pool['per_median'], pool['pbr_median']

    results = []
    for stock, name, corp, is_fin in TARGETS:
        item = raw.get(stock) or {}
        if item.get('error') or not item.get('bars'):
            print(json.dumps(dict(stock=stock, name=name, status='미확인',
                                  detail=item.get('error') or '일봉 없음'), ensure_ascii=False))
            continue
        bars, rules = item['bars'], score_rules(stock)
        last, prior = bars[-1], bars[:-1]

        revenue_now = (item.get('revenue') or (None, None))[0]
        cash = item.get('cashflow')
        dps = item.get('dividend_per_share')
        per, pbr = item.get('per'), item.get('pbr')
        if is_fin:
            value = (100.0 * (pbr_med - pbr) / pbr_med) if (pbr and pbr > 0 and pbr_med) else None
        else:
            value = (100.0 * (per_med - per) / per_med) if (per and per > 0 and per_med) else None
        relative = (((last['close'] / bars[-64]['close'] - 1)
                     - (bench[-1]['close'] / bench[-64]['close'] - 1)) * 100
                    if len(bars) > 63 and len(bench) > 63 else None)
        high20 = max(b['high'] for b in prior[-20:])
        vol20 = sum(b['volume'] for b in prior[-20:]) / 20
        entry = (min(last['close'] / high20, last['volume'] / vol20) * 100
                 if high20 and vol20 else None)

        measured = dict(
            demand=growth(item.get('revenue')),
            profit=growth(item.get('operating')),
            value=value,
            finance=(100.0 * cash / revenue_now) if (cash is not None and revenue_now) else None,
            payout=(100.0 * dps / last['close']) if dps else None,
            relative=relative,
            entry=entry,
        )
        # ★ 2026-12-07 수정(사용자 지적): 금융지주는 score_rules 가 다른 지표를 요구한다.
        #   수요 = 순이자이익+순수수료이익 증가율, 이익 = 지배주주순이익 증가율, 재무 = CET1 비율.
        #   그런데 위에서 계산한 값은 매출 증가율·영업이익 증가율·영업현금흐름÷매출이라 지표가 다르다.
        #   특히 재무는 cuts 가 (10,11,12,13,14)% 인 CET1 기준인데 현금흐름 비율을 넣으면 완전히 틀린다.
        #   CET1 과 지배주주순이익은 DART 주요계정 API 응답에 없어 현재 구할 수 없다.
        #   라벨과 값이 어긋난 채 점수를 주는 것은 틀린 채점이므로 세 항목을 명시적으로
        #   미확인(None → 0점)으로 둔다. 비슷한 다른 지표로 대체하지 않는다.
        #   ★TODO: 금융지주 재무제표(사업보고서 본문·경영공시)에서 CET1 과 지배주주순이익을 받아 채울 것.
        if is_fin:
            measured['demand'] = None
            measured['profit'] = None
            measured['finance'] = None
        # 항목별 근거: 지표 정의 · 실측값 · 구간 · 획득점수 · 만점 · 출처를 한 줄로 남긴다.
        evidence, scores = [], []
        for (key_name, (label, metric, cuts)), cap in zip(rules.items(), LIMITS):
            got = points(measured[key_name], cuts, cap)
            scores.append(got)
            evidence.append(dict(
                항목=label, 지표=metric,
                값=(round(measured[key_name], 2) if isinstance(measured[key_name], float) else '미확인'),
                구간=list(cuts), 점수=got, 만점=cap, 출처=SOURCE[key_name],
            ))
        results.append(dict(total=sum(scores), price_bonus=price_score(last['close']),
                            stock=stock, name=name, close=last['close'], price_date=last['date'],
                            krx_check=item.get('krx_check'), per=per, pbr=pbr,
                            scores=scores, evidence=evidence))

    # 총점 내림차순. 동점이면 가격점수가 높은 쪽(소액 분할매수에 유리)을 앞에 둔다.
    for row in sorted(results, key=lambda r: (r['total'], r['price_bonus']), reverse=True):
        # ★ 2026-12-07 수정(사용자 지적): 이전 이름 pass70 은 '선정 통과'로 오해될 수 있었다.
        #   여기서 검사하는 것은 총점 70점뿐이고 하드 제외(스킬 2-2)는 전혀 보지 않는다.
        #   그래서 이름을 score70_only 로 바꾸고, 하드 제외 미적용 사실을 매 행에 함께 남긴다.
        print(json.dumps(dict(row, score70_only=row['total'] >= 70,
                              hard_exclusion_applied=False,
                              selection_status='점수 상위 후보(선정 아님)'), ensure_ascii=False))
    print(json.dumps(dict(scored=len(results),
                          score70_only=sum(1 for r in results if r['total'] >= 70),
                          hard_exclusion_applied=False,
                          note='하드 제외(계속기업·감사의견·FCF 3년·차환위험)를 적용하지 않았으므로 '
                               '이 숫자를 통과 건수로 쓰지 말 것. 금융지주 3종목은 지표 불일치로 '
                               '수요·이익·재무를 미확인(0점) 처리함.'),
                     ensure_ascii=False))
    return {'results': results}


# 키 확인 → 벤치마크 → 모집단 → 원자료 수집 → 채점 순서로 노드를 잇는다. 분기는 없다.
def build_app(conn):
    """키 확인 → 벤치마크 → 모집단 → 원자료 → 채점 노드를 연결하고 실행 상태를 SQLite에 저장한다.

    korea_daily_report_agent.py 의 그래프와 달리 분기가 없다. 채점은 조건에 따라
    건너뛸 단계가 없고, 모든 단계가 다음 단계의 입력이기 때문이다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_keys', keys_node)
    workflow.add_node('fetch_benchmark', bench_node)
    workflow.add_node('build_value_pool', pool_node)
    workflow.add_node('collect_universe', collect_node)
    workflow.add_node('score_universe', score_node)
    workflow.set_entry_point('check_keys')
    workflow.add_edge('check_keys', 'fetch_benchmark')
    workflow.add_edge('fetch_benchmark', 'build_value_pool')
    workflow.add_edge('build_value_pool', 'collect_universe')
    workflow.add_edge('collect_universe', 'score_universe')
    workflow.add_edge('score_universe', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main(thread_id: str | None = None) -> list[dict]:
    """20종목을 채점하고 JSON 한 줄씩 출력한 뒤 결과 목록을 돌려준다.

    2026-12-07: 반환값을 추가했다. korea_daily_report_agent.py 가 채점 로직을 복제하지 않고
    이 함수를 그대로 재사용해 보고서를 만들기 위해서다.

    2026-12-08: 내부를 LangGraph 그래프로 바꿨다. 반환값과 출력은 그대로다.
    같은 날 파일 이름을 score_korea20.py → score_korea20_agent.py 로 바꿨고(사용자 요청),
    상태 폴더도 logs/score_korea20_agent 로 옮겼다. 이전 폴더는 지우지 않는다(원본 보존).

    thread_id 를 주지 않으면 실행마다 새 ID 를 만든다. 시세·공시는 '지금' 기준이라
    같은 날이라도 이전 체크포인트를 조용히 재사용하면 오래된 값으로 채점하게 되기 때문이다.
    중단된 실행을 이어서 돌리려면 그때 쓴 thread_id 를 그대로 넘기면 된다.
    """
    now = datetime.now(KST)
    state_dir = ROOT / 'logs' / 'score_korea20_agent'
    state_dir.mkdir(parents=True, exist_ok=True)
    config_dict = {'configurable': {'thread_id': thread_id or f'score-{uuid4()}'}}
    with closing(sqlite3.connect(state_dir / 'checkpoints.sqlite',
                                 check_same_thread=False)) as conn:
        app = build_app(conn)
        inputs = {'started_at': now.isoformat()}
        # 중단된 실행이 있으면 inputs 대신 None 을 넘겨 끝난 노드를 건너뛰고 이어서 돈다.
        result = app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)
        return result.get('results') or []


if __name__ == '__main__':
    main()
