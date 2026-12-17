# =============================================================================
# File Name   : stock_agent/score_backtest_korea20_agent.py
# Purpose     : 한국 20종목 100점 채점표의 과거 성과 검증(백테스트) LangGraph 에이전트 — 조회 전용
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : score_korea20_agent.py 의 7항목 채점을 과거 시점마다 다시 계산하고,
#               그 점수가 이후 63거래일(약 3개월) 시장 대비 초과수익과 관계가 있는지 본다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: "배점에 근거가 있냐" → 검증 스크립트)
# 20261213 | Claude | 사용자 요청으로 파일명을 *_agent.py 로 하고 LangGraph 그래프(build_app)로 구성
# 20261213 | Claude | 사용자 요청으로 KRX 공식 Open API(KRX_AUTH_KEY) 대조 노드 collect_krx_daily 추가
# 20261213 | Claude | 사용자 요청으로 1주 금액 점수(price_bonus 5점)를 따로 표시·합계(total_with_price) 검증, 근거 출처를 헤더에 기록
# =============================================================================
# 검증 방법의 근거 (2026-12-13 웹 조사, 사용자 요청으로 헤더에 기록)
# -----------------------------------------------------------------------------
# [1] Deutsche Bank(2014) "Seven Sins of Quantitative Investing"
#     https://columbia.edu/~nyc2107/papers/seven_sins_of_quantitative_investing.pdf
#     - 7대 함정: 생존 편향, 미래 정보 사용(look-ahead), 그럴듯한 이야기 맞추기, 데이터 마이닝,
#       신호 감쇠·회전율(거래비용), 이상치, 비대칭 수익·공매도 비용.
#     - 처방: 시점 기준(point-in-time) 종목 목록·재무, 약 3개월 공시 시차, 규칙 사전 고정,
#       기간 밖(out-of-sample) 검증, 다음 날 체결·비용 반영, 이상치는 순위화.
# [2] CFA Institute Research Foundation "Investment Model Validation"
#     https://rpc.cfainstitute.org/-/media/documents/article/rf-brief/investment-model-validation.pdf
#     - 모델을 '확인'하지 말고 '반박'하려고 검증한다. 같은 기간(in-sample) 결과는 검증이 아니다.
#     - t+1·t+2 체결, 거래비용, 생존·미래정보·지수편입 편향 점검, 시계열 분할 검증, 벤치마크 비교.
# [3] arXiv 2010.08601 "Information Coefficient as a Performance Measure of Stock Selection Models"
#     https://arxiv.org/pdf/2010.08601
#     - 점수와 이후 수익률의 순위상관(IC)을 종목선별 모델의 예측력 지표로 쓴다 → summarize 의 item_ic.
# [4] 김태혁(2017) 「한국주식시장에서 주식 수익률의 횡단면 분석: 가장 적합한 위험요인 조합」,
#     한국자료분석학회지 19(4) https://scholar.kyobobook.co.kr/article/detail/4010027701947
#     - 7팩터 127조합 비교. 한국은 규모(SMB)·유동성(IML)이 가장 중요, 6팩터 조합에 가치·수익성·모멘텀 포함.
#     - 현재 채점표에는 유동성 항목이 없다(검증 해석 시 유의).
# [5] farmdoc(Illinois) "The Profitability of Technical Analysis: A Review"
#     https://farmdoc.illinois.edu/publications/the-profitability-of-technical-analysis-a-review
#     - 기술적 지표(MACD·OBV 류)는 수익성 보고가 있으나 거래비용·데이터 스누핑을 고려하면 근거가 약하다.
# ※ 이 에이전트가 아직 지키지 못한 원칙: 생존 편향 제거, 기간 분할, 다음 날 체결·비용 차감, IC 유의성 검정.
#   (사용자 결정 대기 — 반영 전 결과는 '방향 확인'으로만 읽을 것)
# =============================================================================
"""한국 20종목 채점표 백테스트 에이전트 (조회 전용, DB·발송·주문 없음).

왜 만드나
- pick-stocks 스코어카드의 배점(이익 20, 가치 20, …)과 통과선 75점은 검증 없이 정한 판단값이다.
- 이 에이전트는 '점수가 높았던 종목이 이후 실제로 시장보다 잘 됐는가'를 과거 자료로 확인한다.

방법
1) 리밸런싱 시점: DART 법정 제출 기한 다음 날을 쓴다(그날에는 해당 보고서가 공개돼 있다).
     4/1(전년 사업보고서) · 5/16(1분기) · 8/16(반기) · 11/16(3분기)
2) 각 시점에서 score_korea20_agent 와 **같은 공식·같은 구간(score_rules)** 으로 7항목을 채점한다.
     - 수요·이익·재무: 그 시점 최신 보고서(DART fnlttSinglAcnt / fnlttSinglAcntAll)
     - 환원: 직전 사업보고서 주당 현금배당 ÷ 그 시점 종가
     - 상대강도·매수시점: 그 시점까지의 KIS 수정주가 일봉
3) 이후 HORIZON(63) 거래일 수익률 − 069500(KODEX200) 수익률 = 초과수익.
4) 검증 지표
     - 항목별 IC: 시점마다 '항목 값'과 '초과수익'의 스피어만 순위상관 → 평균. 0보다 꾸준히 크면 예측력 있음.
     - 상위 절반 vs 하위 절반: 시점마다 총점 순으로 나눠 평균 초과수익·적중률(초과수익>0 비율) 비교.
     - 환산 통과선: 가치 20점을 뺀 최대 80점 기준으로 75점을 비례 환산한 60점 이상 vs 미만 비교.
     - 1주 금액 점수(price_bonus, 0~5점, global_stock_agent.price_score): 7항목 합계(total)와 따로 보여 주고,
       합친 점수(total_with_price)로도 IC·상하위 비교를 한 번 더 한다. 사용자 운용 조건(소액 분할매수)용 점수다.
       과거 가격은 KIS 수정주가라 그 시점 실제 1주 금액과 다를 수 있다(액면분할 등).

LangGraph 구성 (파일 아래쪽 build_app 참고)
    check_keys ─┬─(키 없음)→ report_missing_keys → END
                └─(키 있음)→ fetch_benchmark → collect_price_history → collect_krx_daily
                              → collect_fundamentals → score_history → summarize_results → END
    노드마다 체크포인트(SQLite)가 남아, 중간에 끊겨도 같은 thread_id 로 이어서 돌릴 수 있다.

KRX 공식 Open API (KRX_AUTH_KEY, 유가증권 일별매매정보 stk_bydd_trd)
- 진입일·청산일마다 1회 호출해(약 26회, 하루 한도 10,000회) 20종목의 KRX 종가·시가총액·거래대금을 받는다.
- KIS 일봉 종가와 대조해 '일치/차이 있음/자료 없음'을 관측치마다 남긴다. KRX 키가 없으면 '키 미설정'으로 두고
  백테스트 자체는 계속한다(KRX 는 교차 확인용이며 채점 입력이 아니다).

★ 한계 (결과를 읽을 때 반드시 함께 볼 것)
- 가치 20점은 재현하지 않는다(미확인·0점). KIS 현재가 API 는 '지금'의 PER·PBR 만 주므로
  과거 시점 PER·PBR 을 지어낼 수 없다. 그래서 총점 최대치는 80점이다.
- 생존 편향: 대상 20종목은 2026-12 기준 대형주를 고른 목록이다. 과거에 망하거나 밀려난 종목이 빠져 있어
  결과가 실제보다 좋게 나올 수 있다.
- 표본이 작다(20종목 × 약 13시점). 통계적으로 확정된 결론이 아니라 '방향 확인' 수준이다.
- 배당은 수익률에 넣지 않는다(가격 수익률만). 수수료·세금도 빼지 않는다.
- 금융지주 3종목은 원본 에이전트와 같게 수요·이익·재무를 미확인(0점) 처리한다.
- 하드 제외(스킬 2-2)는 원본처럼 적용하지 않는다.
- KIS 일봉은 수정주가(FID_ORG_ADJ_PRC=0), KRX 종가는 그날의 실제 종가다. 그 뒤 액면분할·증자가 있었으면
  '차이 있음'이 정상적으로 나올 수 있다(오류가 아니라 수정주가 영향일 수 있음).

안전 원칙
- 조회만 한다. DB(common/database.py) 연결도 하지 않는다. 결과는 logs/ 아래 JSON 파일과 표준출력에만 남긴다.
- 인증키는 존재 여부(True/False)만 출력한다. 구하지 못한 값은 None(미확인)으로 두고 지어내지 않는다.
"""
from __future__ import annotations

import json
import os
import sqlite3
import statistics
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TypedDict
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 원본 에이전트를 import 하면 .env·보호 secrets 에서 KIS·DART 키 이름만 환경변수로 올라온다.
# 채점 공식·DART 조회·KIS 조회는 복제하지 않고 원본 함수를 그대로 재사용한다(규칙 불일치 방지).
from stock_agent import score_korea20_agent as base  # noqa: E402
from stock_agent.global_stock_agent import LIMITS, score_rules  # noqa: E402
# KRX 공식 Open API 호출(키는 AUTH_KEY 헤더에만 싣는다). import 시 보호 secrets 에서 KRX_AUTH_KEY 를 올린다.
from stock_agent import krx_openapi_probe  # noqa: E402
KRX_DAILY_PATH = '/svc/apis/sto/stk_bydd_trd'   # 유가증권 일별매매정보(2026-12-10 승인)

# ---------------------------------------------------------------------------
# 실행 설정 (실행기가 argv 를 넘기지 않으므로 상수로 둔다)
# ---------------------------------------------------------------------------
YEARS = (2023, 2024, 2025, 2026)  # 리밸런싱 연도 범위
HORIZON = 63                      # 앞으로 볼 거래일 수(약 3개월 = 다음 리밸런싱까지)
LOOKBACK_BARS = 64                # 상대강도 63거래일 계산에 필요한 과거 봉 수
SCALED_PASS = 60                  # 75점 × (80/100). 가치 20점을 뺀 최대 80점 기준 환산 통과선
ITEM_KEYS = ('demand', 'profit', 'value', 'finance', 'payout', 'relative', 'entry')
TOTAL_KEYS = ('total', 'price_bonus', 'total_with_price')   # 관측치 최상위에 있는 점수 키
STATE_DIR = ROOT / 'logs' / 'score_backtest_korea20_agent'   # 체크포인트·결과 JSON 저장 위치

# 리밸런싱 일정: (월, 일, 보고서 연도 오프셋, 보고서 코드)
#   4/1 은 '전년' 사업보고서(11011), 나머지는 '당해' 분기·반기 보고서.
SCHEDULE = (
    (4, 1, -1, '11011'),   # 사업보고서 — 결산 후 90일(3/31) 제출 기한 다음 날
    (5, 16, 0, '11013'),   # 1분기보고서 — 45일(5/15) 기한 다음 날
    (8, 16, 0, '11012'),   # 반기보고서 — 45일(8/14) 기한 이후
    (11, 16, 0, '11014'),  # 3분기보고서 — 45일(11/14) 기한 이후
)


# ---------------------------------------------------------------------------
# 순수 함수 (외부 호출 없음 — tests/test_score_backtest_korea20_agent.py 에서 검사)
# ---------------------------------------------------------------------------
def rebalance_points(years, today: date) -> list[dict]:
    """리밸런싱 시점 목록을 만든다.

    Args:
        years: 연도 목록(예: (2023, 2024)).
        today: 기준일. 이 날 이후의 시점은 아직 공시가 없으므로 뺀다.
    Returns:
        [{'day': 'YYYY-MM-DD', 'bsns_year': 'YYYY', 'reprt_code': '1101x', 'div_year': 'YYYY'}, ...]
        day 는 체크포인트 직렬화를 위해 ISO 문자열로 둔다.
        div_year 는 그 시점에 공개돼 있는 가장 최근 사업보고서 연도(= 배당 기준 연도)다.
    Raises:
        ValueError: years 가 비었거나 정수가 아닌 값이 들어오면(잘못된 입력).
    """
    if not years or not all(isinstance(y, int) for y in years):
        raise ValueError('years 는 정수 연도 목록이어야 합니다')
    points_ = []
    for year in sorted(years):
        for month, day, offset, code in SCHEDULE:
            when = date(year, month, day)
            if when >= today:
                continue
            points_.append(dict(day=when.isoformat(), bsns_year=str(year + offset),
                                reprt_code=code, div_year=str(year - 1)))
    return points_


def index_on_or_after(bars: list[dict], day: date) -> int | None:
    """day 당일 또는 그 이후 첫 거래일의 위치를 돌려준다. 없으면 None.

    리밸런싱 날이 휴장일이어도 다음 거래일 종가로 진입한 것으로 본다.
    """
    target = day.isoformat()
    for i, bar in enumerate(bars):
        if bar['date'] >= target:
            return i
    return None


def measure_at(bars: list[dict], bench: list[dict], i: int, fundamentals: dict,
               is_fin: bool) -> dict:
    """i 번째 봉 시점의 7항목 실측값을 원본 에이전트와 같은 공식으로 계산한다.

    - bars[:i+1] 만 사용한다(미래 자료 누수 방지).
    - 가치는 과거 PER·PBR 을 구할 수 없어 항상 None(미확인)이다.
    - 금융지주는 원본과 같게 수요·이익·재무를 None 으로 둔다.
    """
    last, prior = bars[i], bars[max(0, i - 20):i]
    bench_i = index_on_or_after(bench, date.fromisoformat(last['date']))
    relative = None
    if i >= LOOKBACK_BARS - 1 and bench_i is not None and bench_i >= LOOKBACK_BARS - 1 \
            and bench[bench_i]['date'] == last['date']:
        relative = ((last['close'] / bars[i - 63]['close'] - 1)
                    - (bench[bench_i]['close'] / bench[bench_i - 63]['close'] - 1)) * 100
    entry = None
    if len(prior) == 20:
        high20 = max(b['high'] for b in prior)
        vol20 = sum(b['volume'] for b in prior) / 20
        if high20 and vol20:
            entry = min(last['close'] / high20, last['volume'] / vol20) * 100
    revenue_now = (fundamentals.get('revenue') or (None, None))[0]
    cash = fundamentals.get('cashflow')
    dps = fundamentals.get('dividend_per_share')
    measured = dict(
        demand=base.growth(fundamentals.get('revenue')),
        profit=base.growth(fundamentals.get('operating')),
        value=None,
        finance=(100.0 * cash / revenue_now) if (cash is not None and revenue_now) else None,
        payout=(100.0 * dps / last['close']) if (dps and last['close']) else None,
        relative=relative,
        entry=entry,
    )
    if is_fin:
        measured.update(demand=None, profit=None, finance=None)
    return measured


def score_measured(stock: str, measured: dict) -> list[int]:
    """score_rules(stock) 의 구간과 LIMITS 배점으로 7항목 점수를 돌려준다(원본과 같은 계산)."""
    rules = score_rules(stock)
    return [base.points(measured.get(key), cuts, cap)
            for (key, (_label, _metric, cuts)), cap in zip(rules.items(), LIMITS)]


def forward_excess(bars: list[dict], bench: list[dict], i: int, horizon: int) -> float | None:
    """i 시점부터 horizon 거래일 뒤까지 '종목 수익률 − 벤치마크 수익률'(%p).

    끝 시점이 자료 밖이거나 벤치마크에 같은 날짜가 없으면 None(미확인)이다.
    """
    if horizon <= 0:
        raise ValueError('horizon 은 1 이상이어야 합니다')
    j = i + horizon
    if j >= len(bars):
        return None
    start_b = index_on_or_after(bench, date.fromisoformat(bars[i]['date']))
    end_b = index_on_or_after(bench, date.fromisoformat(bars[j]['date']))
    if start_b is None or end_b is None:
        return None
    if bench[start_b]['date'] != bars[i]['date'] or bench[end_b]['date'] != bars[j]['date']:
        return None
    stock_ret = bars[j]['close'] / bars[i]['close'] - 1
    bench_ret = bench[end_b]['close'] / bench[start_b]['close'] - 1
    return (stock_ret - bench_ret) * 100


def _ranks(values: list[float]) -> list[float]:
    """동점은 평균 순위로 처리한 순위 목록(1부터)."""
    order = sorted(range(len(values)), key=lambda k: values[k])
    ranks = [0.0] * len(values)
    pos = 0
    while pos < len(order):
        end = pos
        while end + 1 < len(order) and values[order[end + 1]] == values[order[pos]]:
            end += 1
        avg = (pos + end) / 2 + 1
        for k in range(pos, end + 1):
            ranks[order[k]] = avg
        pos = end + 1
    return ranks


def spearman(xs: list, ys: list) -> float | None:
    """스피어만 순위상관. None 쌍은 버리고, 5쌍 미만이거나 한쪽이 모두 같은 값이면 None.

    Raises:
        ValueError: xs 와 ys 길이가 다르면(잘못된 입력).
    """
    if len(xs) != len(ys):
        raise ValueError('xs 와 ys 의 길이가 다릅니다')
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    if len(pairs) < 5:
        return None
    rx, ry = _ranks([p[0] for p in pairs]), _ranks([p[1] for p in pairs])
    if len(set(rx)) == 1 or len(set(ry)) == 1:
        return None
    mx, my = statistics.fmean(rx), statistics.fmean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = sum((a - mx) ** 2 for a in rx) ** 0.5
    sy = sum((b - my) ** 2 for b in ry) ** 0.5
    return cov / (sx * sy)


def _group(values: list[float]) -> dict:
    """초과수익 목록의 건수·평균·중앙값·적중률(>0 비율). 비어 있으면 값은 None."""
    if not values:
        return dict(n=0, mean=None, median=None, hit_rate=None)
    return dict(n=len(values), mean=round(statistics.fmean(values), 2),
                median=round(statistics.median(values), 2),
                hit_rate=round(sum(v > 0 for v in values) / len(values), 3))


def summarize(observations: list[dict]) -> dict:
    """관측치(종목×시점)로 항목별 IC, 상·하위 절반 비교, 환산 통과선 비교를 계산한다.

    observations 각 원소: {'day', 'stock', 'total', 'measured': {...}, 'fwd': float|None}
    fwd 가 None 인 관측치는 모두 제외한다.
    """
    valid = [o for o in observations if o.get('fwd') is not None]
    by_day: dict[str, list[dict]] = {}
    for o in valid:
        by_day.setdefault(o['day'], []).append(o)

    # 항목별 IC — 시점마다 계산한 뒤 평균. 양(+)인 시점 비율도 함께 본다.
    #   7항목 + 7항목 합계(total) + 1주 금액 점수(price_bonus) + 둘을 합친 점수(total_with_price)
    ic = {}
    for key in ITEM_KEYS + TOTAL_KEYS:
        per_day = []
        for rows in by_day.values():
            xs = [r.get(key) if key in TOTAL_KEYS else r['measured'].get(key) for r in rows]
            value = spearman(xs, [r['fwd'] for r in rows])
            if value is not None:
                per_day.append(value)
        ic[key] = dict(dates=len(per_day),
                       mean_ic=round(statistics.fmean(per_day), 3) if per_day else None,
                       positive_share=(round(sum(v > 0 for v in per_day) / len(per_day), 3)
                                       if per_day else None))

    # 상위 절반 vs 하위 절반 — 시점 안에서 나눠 시장 국면 차이를 줄인다.
    #   7항목 합계(total) 기준과, 1주 금액 점수를 더한 합계(total_with_price) 기준을 따로 낸다.
    def _halves(score_key: str) -> tuple[list, list]:
        top_, bottom_ = [], []
        for rows in by_day.values():
            ranked = sorted(rows, key=lambda r: r.get(score_key) or 0, reverse=True)
            half = len(ranked) // 2
            top_ += [r['fwd'] for r in ranked[:half]]
            bottom_ += [r['fwd'] for r in ranked[len(ranked) - half:]]
        return top_, bottom_
    top, bottom = _halves('total')
    top_p, bottom_p = _halves('total_with_price')

    passed = [o['fwd'] for o in valid if o['total'] >= SCALED_PASS]
    failed = [o['fwd'] for o in valid if o['total'] < SCALED_PASS]
    return dict(observations=len(valid), dates=len(by_day), item_ic=ic,
                top_half=_group(top), bottom_half=_group(bottom),
                with_price=dict(top_half=_group(top_p), bottom_half=_group(bottom_p)),
                scaled_pass=dict(line=SCALED_PASS, passed=_group(passed), failed=_group(failed)))


def krx_snapshot(rows: list, bas_dd: str) -> dict:
    """KRX stk_bydd_trd 응답 행을 {종목코드: {close, mktcap, trdval}} 로 바꾼다.

    - 요청 거래일(BAS_DD, YYYYMMDD)과 같은 행만 쓴다.
    - 종가가 양수가 아니거나 코드가 없거나 dict 가 아닌 행은 버린다(지어내지 않는다).
    - 시가총액(MKTCAP)·거래대금(ACC_TRDVAL)을 숫자로 못 바꾸면 None(미확인).
    """
    out = {}
    for row in rows or []:
        if not isinstance(row, dict) or row.get('BAS_DD') != bas_dd:
            continue
        close, code = base.number(row.get('TDD_CLSPRC')), row.get('ISU_CD')
        if code and close and close > 0:
            out[code] = dict(close=close, mktcap=base.number(row.get('MKTCAP')),
                             trdval=base.number(row.get('ACC_TRDVAL')))
    return out


def krx_status(kis_close, krx_day: dict | None, stock: str) -> str:
    """KIS 종가와 그날 KRX 종가를 대조한 상태 문구.

    krx_day 가 None 이면 그날 KRX 를 조회하지 못한 것이고, 종목이 없으면 '자료 없음'이다.
    """
    if krx_day is None:
        return '미조회'
    row = krx_day.get(stock)
    if row is None:
        return '자료 없음'
    if kis_close is not None and abs(row['close'] - kis_close) < 0.5:
        return '일치'
    return '차이 있음(수정주가 영향 가능)'


# ---------------------------------------------------------------------------
# 외부 조회 (KIS·DART) — 원본 에이전트의 조회 함수를 재사용한다
# ---------------------------------------------------------------------------
def fetch_bars_range(client, symbol: str, start: date, end: date) -> list[dict]:
    """start~end 기간의 KIS 수정주가 일봉을 모두 모은다(한 번에 최대 100봉이라 뒤에서부터 나눠 받는다)."""
    route, tr_id = base.SETTINGS['kis_routes']['KR']
    rows: list[dict] = []
    cursor = end
    for _ in range(30):  # 안전 상한: 30회 × 약 100봉
        params = dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=symbol,
                      FID_INPUT_DATE_1=max(start, cursor - timedelta(days=140)).strftime('%Y%m%d'),
                      FID_INPUT_DATE_2=cursor.strftime('%Y%m%d'),
                      FID_PERIOD_DIV_CODE='D', FID_ORG_ADJ_PRC='0')
        page = [r for r in base.kis_get(client, route, params, tr_id).get('output2', [])
                if r and r.get('stck_bsop_date')]
        if not page:
            break
        rows.extend(page)
        earliest = min(date.fromisoformat(b['date']) for b in base.parse_bars(page, 'KR'))
        if earliest <= start:
            break
        cursor = earliest - timedelta(days=1)
    return [b for b in base.parse_bars(rows, 'KR') if b['date'] >= start.isoformat()]


def fetch_fundamentals(key: str, corp: str, bsns_year: str, reprt_code: str) -> dict:
    """한 보고서의 매출·영업이익(당기/전기)과 영업활동현금흐름을 읽는다. 실패 항목은 빠진다."""
    out: dict = {}
    main_ = base.dart('fnlttSinglAcnt.json', dict(crtfc_key=key, corp_code=corp,
                                                  bsns_year=bsns_year, reprt_code=reprt_code,
                                                  fs_div='CFS'))
    for row in main_.get('list') or []:
        name = (row.get('account_nm') or '').strip()
        this = base.number(row.get('thstrm_add_amount')) or base.number(row.get('thstrm_amount'))
        prev = base.number(row.get('frmtrm_add_amount')) or base.number(row.get('frmtrm_amount'))
        if name in base.REVENUE_NAMES and 'revenue' not in out:
            out['revenue'] = [this, prev]
        elif name in base.OPERATING_NAMES and 'operating' not in out:
            out['operating'] = [this, prev]
    allacc = base.dart('fnlttSinglAcntAll.json', dict(crtfc_key=key, corp_code=corp,
                                                      bsns_year=bsns_year, reprt_code=reprt_code,
                                                      fs_div='CFS'))
    for row in allacc.get('list') or []:
        if (row.get('account_nm') or '').strip().replace(' ', '') in base.CASHFLOW_NAMES:
            out['cashflow'] = base.number(row.get('thstrm_amount'))
            break
    return out


def fetch_dividend(key: str, corp: str, div_year: str) -> float | None:
    """사업보고서(11011)의 주당 현금배당금 최댓값. 없으면 None(미확인)."""
    alot = base.dart('alotMatter.json', dict(crtfc_key=key, corp_code=corp,
                                             bsns_year=div_year, reprt_code='11011'))
    values = [base.number(r.get('thstrm')) for r in (alot.get('list') or [])
              if '주당' in (r.get('se') or '') and '현금배당금' in (r.get('se') or '')]
    values = [v for v in values if v]
    return max(values) if values else None


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
# 왜 그래프로 두나:
#   조회가 길다(KIS 약 170회 + DART 약 600회, 5~10분). 단계를 노드로 나누면 어느 단계에서
#   끊겼는지 체크포인트에 남고, 같은 thread_id 로 다시 부르면 끝난 조회를 건너뛴다.
#   score_korea20_agent.py 의 그래프 규약(StateGraph·set_entry_point·add_edge·SqliteSaver)을 따른다.
class AgentState(TypedDict, total=False):
    started_at: str        # 실행 시작 시각(ISO, KST). 노드 사이에서 같은 시각을 쓴다.
    points: list           # 리밸런싱 시점 목록(rebalance_points 결과)
    keys_ok: bool          # KIS·DART 인증키가 모두 있는지
    bench: list            # 069500 일봉(상대강도·초과수익의 시장 기준)
    bars: dict             # 종목코드 → 일봉 목록
    failures: list         # 조회 실패 기록(종목·단계·예외 이름). 숫자를 지어내지 않는다.
    krx: dict              # 'YYYY-MM-DD' → krx_snapshot 결과(진입일·청산일만)
    krx_note: str          # KRX 조회 전체 상태('조회함' / '키 미설정')
    fundamentals: dict     # '종목코드|시점' → 그 시점 보고서 실적 + 직전 사업보고서 배당
    observations: list     # 종목×시점 채점 결과와 이후 초과수익
    summary: dict          # 최종 요약(summarize 결과 + 한계·저장 경로)


def _range(state: AgentState) -> tuple[date, date]:
    """일봉 조회 기간: 첫 시점 130일 전(상대강도 63거래일 + 여유) ~ 실행일 전날(장중 봉 제외)."""
    first = date.fromisoformat(state['points'][0]['day'])
    today = datetime.fromisoformat(state['started_at']).date()
    return first - timedelta(days=130), today - timedelta(days=1)


# 인증키 존재 여부와 리밸런싱 시점을 정한다. 키 값은 절대 출력하지 않는다.
def keys_node(state: AgentState) -> dict:
    """키 존재 여부(True/False)·검증 기간을 출력하고, 시점 목록과 keys_ok 를 상태에 넣는다."""
    keys = {n: bool(os.getenv(n)) for n in base.KEY_NAMES}
    points_ = rebalance_points(YEARS, datetime.fromisoformat(state['started_at']).date())
    print(json.dumps(dict(keys=keys, years=list(YEARS), horizon_bars=HORIZON,
                          krx_key={krx_openapi_probe.KEY_NAME: bool(os.getenv(krx_openapi_probe.KEY_NAME))},
                          rebalance_points=len(points_),
                          run_at_kst=datetime.fromisoformat(state['started_at'])
                          .strftime('%Y-%m-%d %H:%M:%S')), ensure_ascii=False))
    return {'points': points_, 'keys_ok': all(keys.values()) and bool(points_)}


def route_after_keys(state: AgentState) -> str:
    """분기 한 곳: 키·시점이 없으면 'missing', 있으면 'run'."""
    return 'run' if state.get('keys_ok') else 'missing'


# 키가 없으면 조회하지 않고 이유만 남기고 끝낸다.
def missing_node(state: AgentState) -> dict:
    """인증키 미설정 또는 검증 시점 없음으로 실행하지 않았다는 요약을 남긴다."""
    summary = dict(error='KIS·DART 인증키 미설정 또는 검증 시점 없음 — 조회하지 않음')
    print(json.dumps(dict(summary=summary), ensure_ascii=False))
    return {'summary': summary}


# 상대강도와 초과수익의 기준이 되는 시장 일봉을 모은다.
def bench_node(state: AgentState) -> dict:
    """069500 일봉을 검증 기간 전체로 모아 상태에 넣는다."""
    start, end = _range(state)
    bench = fetch_bars_range(base._client(), base.BENCH, start, end)
    print(json.dumps(dict(benchmark=base.BENCH, bars=len(bench),
                          first=bench[0]['date'] if bench else None,
                          last=bench[-1]['date'] if bench else None), ensure_ascii=False))
    return {'bench': bench}


# 20종목 일봉을 모은다. 한 종목이 실패해도 나머지는 계속 모은다.
def bars_node(state: AgentState) -> dict:
    """종목별 KIS 수정주가 일봉을 모은다. 실패는 failures 에 남긴다."""
    start, end = _range(state)
    client, bars, failures = base._client(), {}, list(state.get('failures') or [])
    for stock, name, _corp, _fin in base.TARGETS:
        try:
            bars[stock] = fetch_bars_range(client, stock, start, end)
        except Exception as exc:  # 숫자를 지어내지 않고 실패만 기록한다
            failures.append(dict(stock=stock, stage='bars', error=type(exc).__name__))
            continue
        print(json.dumps(dict(stock=stock, name=name, bars=len(bars[stock])), ensure_ascii=False))
    return {'bars': bars, 'failures': failures}


# KRX 공식 Open API 로 진입일·청산일의 종가·시가총액·거래대금을 받는다(교차 확인용).
def krx_node(state: AgentState) -> dict:
    """진입일·청산일 목록을 만들어 날짜마다 stk_bydd_trd 를 1회 호출한다.

    KRX 키가 없으면 호출하지 않고 krx_note='키 미설정' 으로 넘긴다(백테스트는 계속).
    호출 실패한 날짜는 failures 에 stage='krx' 로 남기고 krx 에 넣지 않는다(→ '미조회').
    """
    key = os.getenv(krx_openapi_probe.KEY_NAME, '')
    days = set()
    for bars in state['bars'].values():
        for point in state['points']:
            i = index_on_or_after(bars, date.fromisoformat(point['day']))
            if i is None:
                continue
            days.add(bars[i]['date'])
            if i + HORIZON < len(bars):
                days.add(bars[i + HORIZON]['date'])
    if not key:
        print(json.dumps(dict(krx='키 미설정', dates=len(days)), ensure_ascii=False))
        return {'krx': {}, 'krx_note': '키 미설정'}
    krx, failures = {}, list(state.get('failures') or [])
    for day in sorted(days):
        bas_dd = day.replace('-', '')
        reply = krx_openapi_probe.call(KRX_DAILY_PATH, key, bas_dd)
        rows = (reply.get('data') or {}).get('OutBlock_1') if reply.get('ok') else None
        if not isinstance(rows, list):
            failures.append(dict(stock='*', stage='krx', day=day,
                                 error=str(reply.get('status') or reply.get('error') or '응답 형식')))
            continue
        krx[day] = krx_snapshot(rows, bas_dd)
    print(json.dumps(dict(krx='조회함', dates=len(days), fetched=len(krx),
                          failed=len(days) - len(krx)), ensure_ascii=False))
    return {'krx': krx, 'krx_note': '조회함', 'failures': failures}


# 시점별 DART 실적과 배당을 모은다. 가장 오래 걸리는 노드다.
def fundamentals_node(state: AgentState) -> dict:
    """'종목|시점' 마다 그 시점 보고서 실적과 직전 사업보고서 배당을 모은다."""
    key, fundamentals, dividends = os.getenv('DART_API_KEY', ''), {}, {}
    for stock, _name, corp, _fin in base.TARGETS:
        if not state['bars'].get(stock):
            continue
        for point in state['points']:
            item = fetch_fundamentals(key, corp, point['bsns_year'], point['reprt_code'])
            div_key = f"{corp}|{point['div_year']}"
            if div_key not in dividends:
                dividends[div_key] = fetch_dividend(key, corp, point['div_year'])
            item['dividend_per_share'] = dividends[div_key]
            fundamentals[f"{stock}|{point['day']}"] = item
    print(json.dumps(dict(fundamentals=len(fundamentals), dividend_lookups=len(dividends)),
                     ensure_ascii=False))
    return {'fundamentals': fundamentals}


# 모은 자료로 시점마다 채점하고 이후 초과수익을 붙인다. 외부 조회가 없다.
def score_node(state: AgentState) -> dict:
    """종목×시점마다 7항목 점수와 이후 HORIZON 거래일 초과수익을 계산한다."""
    bench, observations, krx = state['bench'], [], state.get('krx') or {}
    for stock, name, _corp, is_fin in base.TARGETS:
        bars = state['bars'].get(stock) or []
        for point in state['points']:
            i = index_on_or_after(bars, date.fromisoformat(point['day']))
            if i is None:
                continue
            fundamentals = state['fundamentals'].get(f"{stock}|{point['day']}") or {}
            measured = measure_at(bars, bench, i, fundamentals, is_fin)
            scores = score_measured(stock, measured)
            # KRX 교차 확인: 진입일·청산일 종가 대조 + 진입일 시가총액·거래대금(채점에는 쓰지 않는다)
            entry_day = krx.get(bars[i]['date'])
            exit_bar = bars[i + HORIZON] if i + HORIZON < len(bars) else None
            entry_row = (entry_day or {}).get(stock)
            krx_check = dict(
                entry=krx_status(bars[i]['close'], entry_day, stock),
                exit=(krx_status(exit_bar['close'], krx.get(exit_bar['date']), stock)
                      if exit_bar else '청산일 없음'),
                mktcap=entry_row['mktcap'] if entry_row else None,
                trdval=entry_row['trdval'] if entry_row else None,
            ) if state.get('krx_note') == '조회함' else dict(entry=state.get('krx_note') or '미조회')
            # 1주 금액 점수: 7항목 합계와 섞지 않고 따로 두고, 합친 값도 함께 남긴다.
            price_bonus = base.price_score(bars[i]['close'])
            observations.append(dict(day=point['day'], stock=stock, name=name,
                                     entry_date=bars[i]['date'], total=sum(scores),
                                     price_bonus=price_bonus, total_with_price=sum(scores) + price_bonus,
                                     scores=scores, measured=measured, krx_check=krx_check,
                                     fwd=forward_excess(bars, bench, i, HORIZON)))
    print(json.dumps(dict(observations=len(observations),
                          with_forward=sum(o['fwd'] is not None for o in observations)),
                     ensure_ascii=False))
    return {'observations': observations}


# 요약 통계를 내고 결과 JSON 을 logs/ 아래에 저장한다(DB 저장 없음).
def summary_node(state: AgentState) -> dict:
    """summarize 결과에 기간·실패·한계를 붙여 출력하고 JSON 파일로 저장한다."""
    started = datetime.fromisoformat(state['started_at'])
    summary = summarize(state['observations'])
    summary.update(run_at_kst=started.strftime('%Y-%m-%d %H:%M:%S'),
                   period=[state['points'][0]['day'], state['points'][-1]['day']],
                   horizon_bars=HORIZON, failures=state.get('failures') or [],
                   krx=dict(note=state.get('krx_note') or '미조회',
                            entry=dict(Counter(o['krx_check']['entry'] for o in state['observations'])),
                            exit=dict(Counter(o['krx_check'].get('exit', '-')
                                              for o in state['observations']))),
                   caveats=['가치 20점 미재현(과거 PER·PBR 없음) → 총점 최대 80점, 통과선 60점 환산',
                            '생존 편향: 2026-12 기준 대형주 20종목',
                            '표본 작음: 방향 확인 수준',
                            '배당·수수료·세금 미반영(가격 수익률)',
                            '금융지주 3종목 수요·이익·재무 미확인(0점)',
                            '하드 제외 미적용',
                            'KRX 대조 차이는 KIS 수정주가 영향일 수 있음'])
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    out_file = STATE_DIR / f"result_{started.strftime('%Y%m%d_%H%M%S')}.json"
    out_file.write_text(json.dumps(dict(summary=summary, observations=state['observations']),
                                   ensure_ascii=False, indent=2), encoding='utf-8')
    summary['saved'] = str(out_file.relative_to(ROOT))
    print(json.dumps(dict(summary=summary), ensure_ascii=False))
    return {'summary': summary}


# 키 확인 → (키 없음 | 벤치마크 → 일봉 → 실적 → 채점 → 요약) 으로 분기한다.
def build_app(conn):
    """백테스트 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      check_keys 뒤 — 인증키나 검증 시점이 없으면 이유만 남기고 끝내고,
      있으면 벤치마크 → 일봉 → 실적 → 채점 → 요약으로 간다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_keys', keys_node)
    workflow.add_node('report_missing_keys', missing_node)
    workflow.add_node('fetch_benchmark', bench_node)
    workflow.add_node('collect_price_history', bars_node)
    workflow.add_node('collect_krx_daily', krx_node)
    workflow.add_node('collect_fundamentals', fundamentals_node)
    workflow.add_node('score_history', score_node)
    workflow.add_node('summarize_results', summary_node)
    workflow.set_entry_point('check_keys')
    workflow.add_conditional_edges('check_keys', route_after_keys,
                                   {'missing': 'report_missing_keys',
                                    'run': 'fetch_benchmark'})
    workflow.add_edge('report_missing_keys', END)
    workflow.add_edge('fetch_benchmark', 'collect_price_history')
    workflow.add_edge('collect_price_history', 'collect_krx_daily')
    workflow.add_edge('collect_krx_daily', 'collect_fundamentals')
    workflow.add_edge('collect_fundamentals', 'score_history')
    workflow.add_edge('score_history', 'summarize_results')
    workflow.add_edge('summarize_results', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main(thread_id: str | None = None) -> dict:
    """백테스트를 실행하고 요약(dict)을 돌려준다.

    thread_id 를 주지 않으면 실행마다 새 ID 를 만든다(이전 체크포인트를 조용히 재사용하지 않는다).
    중단된 실행을 이어서 돌리려면 그때 출력된 thread_id 를 그대로 넘기면 된다.
    """
    now = datetime.now(base.KST)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config_dict = {'configurable': {'thread_id': thread_id or f'backtest-{uuid4()}'}}
    print(json.dumps(dict(thread_id=config_dict['configurable']['thread_id']), ensure_ascii=False))
    with closing(sqlite3.connect(STATE_DIR / 'checkpoints.sqlite',
                                 check_same_thread=False)) as conn:
        app = build_app(conn)
        inputs = {'started_at': now.isoformat()}
        # 중단된 실행이 있으면 inputs 대신 None 을 넘겨 끝난 노드를 건너뛰고 이어서 돈다.
        result = app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)
        return result.get('summary') or {}


if __name__ == '__main__':
    main()
