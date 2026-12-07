"""한국 후보 20종목 100점 정식 채점 + 항목별 근거 출력 (2026-12-07, 조회 전용).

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

★ 가치 지표의 한계 (반드시 함께 읽을 것)
  - score_rules 의 가치 지표 정의는 '동종(업종) 중앙값 대비 할인율'이다.
  - 업종 중앙값은 상장사 전수 조사가 필요해(약 5,000회 호출) 오늘 범위에서 불가능하다.
  - KOSPI200 전체 목록도 아직 받을 수 없다. KIS 는 상위 30종목만 주고, KRX 공식 Open API 는
    인증키는 발급됐으나 서비스별 이용신청 승인 전이라 401 이 온다(2026-12-07 확인).
    또한 KRX 공식 API 에는 '지수 구성종목' 서비스 자체가 없어, 승인 후에도
    유가증권 일별매매정보의 시가총액 상위 200종목으로 대신해야 한다.
  - 그래서 2026-12-07 사용자 승인에 따라 **KODEX200 상위 30종목 중앙값**을 임시 기준으로 쓴다.
    대형주에 치우친 모집단이므로 '싸다/비싸다'는 대형주 대비 상대 평가로만 읽어야 한다.
  - ★TODO(모집단 교체): KRX Open API 의 '유가증권 일별매매정보'(stk_bydd_trd) 서비스
    이용신청이 승인되면, 그 응답의 시가총액으로 **시가총액 상위 200종목**을 뽑아 모집단을 교체할 것.
    교체 전까지 가치 20점은 '대형주 30종목 대비 상대 평가'이며 업종 중앙값이 아니다.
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
import statistics
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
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
        if not os.getenv(name) and values.get(name):
            os.environ[name] = values[name]

from harness.stock_analysis import KisMarketData, parse_bars, SETTINGS  # noqa: E402
from stack_agent.global_stock_agent import LIMITS, price_score, score_rules  # noqa: E402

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
    'value': 'KIS inquire-price PER/PBR + KODEX200 상위30 중앙값(업종 중앙값 아님)',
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


def main() -> list[dict]:
    """20종목을 채점하고 JSON 한 줄씩 출력한 뒤 결과 목록을 돌려준다.

    2026-12-07: 반환값을 추가했다. korea_daily_report.py 가 채점 로직을 복제하지 않고
    이 함수를 그대로 재사용해 보고서를 만들기 위해서다. 출력 동작은 바뀌지 않았다.
    """
    print(json.dumps(dict(keys={n: bool(os.getenv(n)) for n in KEY_NAMES},
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          report=f'DART {YEAR} reprt {REPRT}(3분기보고서, 연결) / 배당 {DIV_YEAR} 사업보고서',
                          pass_line='100점 만점 70점'), ensure_ascii=False))

    client = KisMarketData()
    bench = fetch_bars(client, BENCH)
    print(json.dumps(dict(benchmark=BENCH, bars=len(bench),
                          last_date=bench[-1]['date'] if bench else None), ensure_ascii=False))

    pool = build_value_pool(client)
    print(json.dumps(dict(value_pool='KODEX200 상위 30종목',
                          members=len(pool['members']),
                          per_median=pool['per_median'], per_samples=pool['per_samples'],
                          pbr_median=pool['pbr_median'], pbr_samples=pool['pbr_samples'],
                          caveat='업종 중앙값이 아님. 대형주 편중이라 상대 평가로만 해석할 것'),
                     ensure_ascii=False))
    per_med, pbr_med = pool['per_median'], pool['pbr_median']

    key = os.getenv('DART_API_KEY', '')
    raw: dict[str, dict] = {}
    for stock, name, corp, is_fin in TARGETS:
        try:
            raw[stock] = collect(client, key, stock, corp)
        except Exception as exc:
            raw[stock] = {'error': type(exc).__name__}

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
                            stock=stock, name=name, close=last['close'], per=per, pbr=pbr,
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
    return results


if __name__ == '__main__':
    main()
