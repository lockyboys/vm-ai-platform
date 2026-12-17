# =============================================================================
# File Name   : stock_agent/score_weight_validation_agent.py
# Purpose     : 채점표 항목별 예측력(IC)으로 배점·통과선을 데이터로 계산하고, 뒤 기간에서 검증하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : collect_krx_dart_history_agent.py 가 채운 로컬 캐시(유가증권 전 종목 일별 시세 + DART)를 읽어
#               앞 기간(2015~2021)에서 배점을 정하고 뒤 기간(2022~)에서 그대로 적용해 통하는지 본다. 외부 호출 없음.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: "배점 숫자와 75점 통과선 근거 확보")
# =============================================================================
"""채점표 배점·통과선 검증 에이전트.

판단 기준 (2026-12-13 사용자와 합의)
  ① 앞 기간(TRAIN_END 이전) 항목별 월간 순위상관(IC)의 t-값이 T_MIN(3.0) 이상인 항목만 배점을 받는다.
     3.0 근거: Harvey·Liu·Zhu(2016) "...and the Cross-Section of Expected Returns", RFS 29(1) —
     수많은 팩터를 시험하는 다중검정 때문에 새 팩터는 t > 3.0 을 넘어야 한다고 제시.
     https://nber.org/papers/w20592
  ② 뒤 기간에서도 IC 부호가 같아야 한다.
  ③ 거래비용(COST, 왕복 0.25% — 설정값, 실제 요율 미확인)을 빼고도 통과선 이상 종목군이 시장 평균을 넘어야 한다.
  세 기준을 못 넘은 항목·통과선은 '근거 없음'으로 보고한다(지어내지 않는다).

방법
- 시점: 매월 첫 거래일(리밸런싱). 수익률: 그 뒤 HORIZON(21)거래일. 월간 표본끼리 기간이 겹치지 않아
  IC 의 t-값(평균 ÷ 표준오차)을 그대로 쓸 수 있다(63거래일로 매월 재면 표본이 겹쳐 t-값이 부풀려진다).
- 모집단: 그날 KRX 유가증권 종가가 있고, 시가총액 1,000억원 이상, 직전 20일 평균 거래대금 10억원 이상
  (pick-small-budget-stocks 하드 제외 기준과 같은 값).
- 초과수익: 종목 수익률 − 그날 모집단 동일가중 평균. 상장폐지로 끝 가격이 없으면 마지막 종가까지의 수익률.
- 재무는 공시 기한 다음 날부터만 쓴다(미래 정보 사용 금지): 1분기 5/16, 반기 8/15, 3분기 11/15, 사업 다음해 4/1.
- 분할·병합: 상장주식수가 1.5배 이상/0.67배 이하로 바뀌고 가격이 반대로 움직이면 분할로 보고 수익률을 보정.

항목 (높을수록 좋다는 방향으로 정의)
  A 일반 선별: demand(매출 증가율) · profit(영업이익 증가율) · value_ep(이익수익률 E/P) · value_bp(B/P)
              · finance(영업현금흐름/매출) · payout(배당수익률) · relative(63일 수익률) · entry(min(종가/20일고점, 거래량/20일평균))
  B 소액 선별: trend(20·50일선·상대강도 6개 조건 충족 수) · breakout(20일 종가 신고가 여부)
              · low_vol(−2×ATR20/종가) · liquidity(20일 평균 거래대금 로그)
  손익비(목표가 필요)는 과거 시점에 정의할 목표가가 없어 검증하지 않는다(미검증으로 보고).
- 현재 사람이 정한 A 배점(global_stock_agent.score_rules·LIMITS)으로 매긴 점수도 같은 방식으로 평가해 비교한다.
  금융업 대체 지표(CET1 등)는 과거 자료가 없어 모든 종목에 일반 규칙을 적용한다(한계).

LangGraph 구성 (build_app 참고)
    check_cache ─┬─(자료 부족)→ report_insufficient → END
                 └─(충분)→ build_panel → train_items → derive_weights → test_validation → summarize → END
    큰 배열(가격 패널)은 체크포인트에 넣지 않고 모듈 변수 _PANEL 에 둔다(체크포인트 비대화 방지).
"""
from __future__ import annotations

import bisect
import json
import math
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent.collect_krx_dart_history_agent import DB_PATH  # noqa: E402
from stock_agent.global_stock_agent import LIMITS, score_rules  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
STATE_DIR = ROOT / 'logs' / 'score_weight_validation_agent'
TRAIN_END = '20220101'        # 앞 기간: 이 날짜 이전 / 뒤 기간: 이후
HORIZON = 21                  # 월간 비중첩 수익률(거래일)
T_MIN = 3.0                   # Harvey·Liu·Zhu(2016) 다중검정 기준
COST = 0.0025                 # 왕복 거래비용 0.25%(설정값, 실제 요율 미확인)
MIN_MKTCAP = 1e11             # 1,000억원
MIN_VALUE20 = 1e9             # 20일 평균 거래대금 10억원
MIN_STOCKS = 30               # IC 를 계산할 최소 종목 수
MIN_MONTHS = 24               # 앞·뒤 기간 각각 최소 월 수(못 채우면 자료 부족)
THRESHOLDS = list(range(40, 100, 5))
A_ITEMS = ('demand', 'profit', 'value_ep', 'value_bp', 'finance', 'payout', 'relative', 'entry')
B_ITEMS = ('trend', 'breakout', 'low_vol', 'liquidity')
ITEMS = A_ITEMS + B_ITEMS
REVENUE = ('매출액', '영업수익', '수익(매출액)')
OPERATING = ('영업이익', '영업이익(손실)')
EQUITY = ('자본총계',)
AVAIL = {'11013': (0, 5, 16), '11012': (0, 8, 15), '11014': (0, 11, 15), '11011': (1, 4, 1)}  # (연도+, 월, 일)
ANNUALIZE = {'11013': 4.0, '11012': 2.0, '11014': 4.0 / 3.0, '11011': 1.0}
_PANEL: dict = {}             # run_id → 패널(큰 배열). 체크포인트에 넣지 않는다.


# ---------------------------------------------------------------------------
# 통계 순수 함수 (tests/test_score_weight_validation_agent.py 에서 검사)
# ---------------------------------------------------------------------------
def rank_avg(values: list[float]) -> list[float]:
    """동점은 평균 순위(1부터)로 매긴다. breakout 같은 0/1 항목도 바르게 다룬다."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(x: list[float], y: list[float]) -> float | None:
    """순위상관. 길이가 다르거나 3개 미만이거나 한쪽이 상수면 None."""
    if len(x) != len(y) or len(x) < 3:
        return None
    rx, ry = rank_avg(x), rank_avg(y)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sxx = sum((a - mx) ** 2 for a in rx)
    syy = sum((b - my) ** 2 for b in ry)
    return None if sxx == 0 or syy == 0 else sxy / math.sqrt(sxx * syy)


def series_stats(values: list[float]) -> dict:
    """월별 값 목록의 평균·표준편차·t-값(평균 ÷ 표준오차)·양수 비율. 2개 미만이면 t=None."""
    vals = [v for v in values if v is not None and not math.isnan(v)]
    n = len(vals)
    if n == 0:
        return dict(n=0, mean=None, sd=None, t=None, hit=None)
    mean = sum(vals) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else None
    t = mean / (sd / math.sqrt(n)) if sd else None
    return dict(n=n, mean=round(mean, 5), sd=round(sd, 5) if sd else sd, t=round(t, 2) if t is not None else None,
                hit=round(sum(v > 0 for v in vals) / n, 3))


def derive_weights(train: dict[str, dict], t_min: float = T_MIN) -> dict[str, dict]:
    """앞 기간 항목 통계로 배점(합계 100)을 계산한다.

    - mean IC > 0 이고 t ≥ t_min → 배점 ∝ mean IC. 정수로 반올림하고 최대 나머지 방식으로 합계를 100에 맞춘다.
    - mean IC < 0 이고 |t| ≥ t_min → '역방향 유의(배점 0)'. 그 외 → '유의하지 않음(배점 0)'.
    """
    keep = {k: s['mean'] for k, s in train.items() if s.get('t') is not None and s['mean'] and s['mean'] > 0
            and s['t'] >= t_min}
    out = {}
    for k, s in train.items():
        if k in keep:
            out[k] = dict(status='유의(배점)', weight=0)
        elif s.get('t') is not None and s['mean'] and s['mean'] < 0 and abs(s['t']) >= t_min:
            out[k] = dict(status='역방향 유의(배점 0)', weight=0)
        else:
            out[k] = dict(status='유의하지 않음(배점 0)', weight=0)
    total = sum(keep.values())
    if total > 0:
        raw = {k: v / total * 100 for k, v in keep.items()}
        base = {k: int(v) for k, v in raw.items()}
        for k in sorted(raw, key=lambda k: raw[k] - base[k], reverse=True)[:100 - sum(base.values())]:
            base[k] += 1
        for k, w in base.items():
            out[k]['weight'] = w
    return out


def pct_ranks(values: list[float | None]) -> list[float]:
    """값이 있는 종목만 0~1 백분위로 바꾼다. 값이 없으면 0(채점표의 '미확인 = 0점'과 같다)."""
    idx = [i for i, v in enumerate(values) if v is not None and not math.isnan(v)]
    out = [0.0] * len(values)
    if len(idx) < 2:
        return out
    ranks = rank_avg([values[i] for i in idx])
    for i, r in zip(idx, ranks):
        out[i] = (r - 1) / (len(idx) - 1)
    return out


def composite(factors: dict[str, list], weights: dict[str, int]) -> list[float]:
    """항목별 백분위 × 배점을 더해 0~100 점수를 만든다."""
    n = len(next(iter(factors.values()))) if factors else 0
    score = [0.0] * n
    for k, w in weights.items():
        if w and k in factors:
            for i, p in enumerate(pct_ranks(factors[k])):
                score[i] += w * p
    return score


def current_points(item: str, value: float | None) -> int:
    """지금 사람이 정한 A 배점(global_stock_agent)의 구간 점수. 값이 없으면 0."""
    keys = list(score_rules('000000').keys())          # 일반 종목 규칙(금융 대체 지표 없음)
    if item not in keys or value is None or math.isnan(value):
        return 0
    cap = LIMITS[keys.index(item)]
    cuts = score_rules('000000')[item][2]
    return cap * sum(value >= c for c in cuts) // 5


def availability(year: str, reprt: str) -> str:
    """보고서를 쓸 수 있는 첫날(YYYYMMDD). 공시 기한 다음 날 기준."""
    plus, month, day = AVAIL[reprt]
    return f'{int(year) + plus:04d}{month:02d}{day:02d}'


def split_adjusted(close: list[float | None], shares: list[float | None]) -> list[float | None]:
    """분할·병합을 보정한 가격 지수(첫 값 = 첫 종가).

    상장주식수 비율 s 가 1.5 이상 또는 0.67 이하이고, 가격비 r 과 곱한 r×s 가 1에 가까우면(±50%) 분할로 본다.
    """
    out: list[float | None] = []
    level, prev_c, prev_s = None, None, None
    for c, s in zip(close, shares):
        if c is None or (isinstance(c, float) and math.isnan(c)):
            out.append(None)
            continue
        if level is None:
            level = c
        elif prev_c:
            r = c / prev_c
            ratio = (s / prev_s) if (s and prev_s) else 1.0
            if (ratio >= 1.5 or ratio <= 0.67) and abs(r * ratio - 1) < 0.5:
                r = r * ratio
            level *= r
        out.append(level)
        prev_c, prev_s = c, s
    return out


# ---------------------------------------------------------------------------
# 패널 만들기 (캐시 DB 읽기)
# ---------------------------------------------------------------------------
def load_fundamentals(conn: sqlite3.Connection) -> dict[str, list[dict]]:
    """corp_code → 공시 가용일 순으로 정렬한 보고서 목록(매출·영업이익·순이익·자본·영업현금흐름)."""
    rows = conn.execute('SELECT corp_code, bsns_year, reprt_code, fs_div, account_nm, thstrm, thstrm_add, '
                        'frmtrm, frmtrm_add FROM dart_main').fetchall()
    by_key: dict = {}
    for corp, year, reprt, fs, name, th, th_add, fr, fr_add in rows:
        rec = by_key.setdefault((corp, year, reprt), {'CFS': {}, 'OFS': {}})
        rec.setdefault(fs or 'OFS', {})[name] = (th_add if th_add is not None else th,
                                                 fr_add if fr_add is not None else fr, th)
    ocf = {(c, y, r): v for c, y, r, v in conn.execute('SELECT corp_code, bsns_year, reprt_code, ocf FROM dart_cashflow')}
    out: dict[str, list[dict]] = {}
    for (corp, year, reprt), rec in by_key.items():
        acc = rec.get('CFS') or rec.get('OFS') or {}
        pick = lambda names: next((acc[n] for n in names if n in acc), (None, None, None))  # noqa: E731
        ni = next((v for k, v in acc.items() if k.startswith('당기순이익')), (None, None, None))
        out.setdefault(corp, []).append(dict(avail=availability(year, reprt), year=year, reprt=reprt,
                                             revenue=pick(REVENUE), operating=pick(OPERATING), net=ni,
                                             equity=pick(EQUITY), ocf=ocf.get((corp, year, reprt))))
    for reports in out.values():
        reports.sort(key=lambda r: r['avail'])
    return out


def as_of(reports: list[dict], day: str) -> dict | None:
    """day 시점에 쓸 수 있는 가장 최근 보고서."""
    i = bisect.bisect_right([r['avail'] for r in reports], day)
    return reports[i - 1] if i else None


def build_panel_data(conn: sqlite3.Connection) -> dict:
    """가격 패널(날짜 × 종목)과 재무·배당 사전을 만든다."""
    days = [r[0] for r in conn.execute('SELECT bas_dd FROM krx_day_done WHERE rows > 0 ORDER BY bas_dd')]
    pos = {d: i for i, d in enumerate(days)}
    series: dict[str, dict[str, list]] = {}
    for d, code, c, h, low, v, val, cap, sh in conn.execute(
            'SELECT bas_dd, isu_cd, close, high, low, volume, value, mktcap, shares FROM krx_daily'):
        s = series.get(code)
        if s is None:
            s = series[code] = {k: [None] * len(days) for k in ('close', 'high', 'low', 'volume', 'value',
                                                                 'mktcap', 'shares')}
        i = pos.get(d)
        if i is None:
            continue
        for k, x in zip(('close', 'high', 'low', 'volume', 'value', 'mktcap', 'shares'), (c, h, low, v, val, cap, sh)):
            s[k][i] = x
    for s in series.values():
        s['adj'] = split_adjusted(s['close'], s['shares'])
    corp = {r[0]: r[1] for r in conn.execute('SELECT stock_code, corp_code FROM corp_codes')}
    dps = {(c, y): v for c, y, v in conn.execute('SELECT corp_code, bsns_year, dps FROM dart_dividend')}
    return dict(days=days, series=series, corp=corp, fund=load_fundamentals(conn), dps=dps)


def _mean(xs: list) -> float | None:
    vals = [x for x in xs if x is not None]
    return sum(vals) / len(vals) if vals else None


def _ret(adj: list, a: int, b: int) -> float | None:
    """adj[a] → adj[b] 수익률. b 가 비어 있으면 a~b 사이 마지막 값(상장폐지 처리)."""
    if a < 0 or adj[a] is None:
        return None
    end = next((adj[j] for j in range(min(b, len(adj) - 1), a, -1) if adj[j] is not None), None)
    return None if end is None else end / adj[a] - 1


def factors_at(panel: dict, t: int) -> tuple[list[str], dict[str, list], list[float], dict[str, list]]:
    """t 시점 모집단 종목, 항목 원값(높을수록 좋음), 다음 HORIZON 초과수익, 현재 배점용 원값을 계산한다."""
    day = panel['days'][t]
    codes, fac, fwd, raw_cur = [], {k: [] for k in ITEMS}, [], {k: [] for k in score_rules('000000')}
    for code, s in panel['series'].items():
        c, cap = s['close'][t], s['mktcap'][t]
        if c is None or cap is None or cap < MIN_MKTCAP or t < 63:
            continue
        v20 = _mean(s['value'][t - 20:t])
        if v20 is None or v20 < MIN_VALUE20:
            continue
        r = _ret(s['adj'], t, t + HORIZON)
        if r is None:
            continue
        adj = s['adj']
        rel = _ret(adj, t - 63, t)
        hi20 = max([x for x in s['high'][t - 20:t] if x is not None], default=None)
        vol20 = _mean(s['volume'][t - 20:t])
        entry = (min(c / hi20, (s['volume'][t] or 0) / vol20) * 100) if hi20 and vol20 else None
        closes = [x for x in adj[max(0, t - 60):t + 1] if x is not None]
        ma20 = _mean(closes[-20:]) if len(closes) >= 20 else None
        ma50 = _mean(closes[-50:]) if len(closes) >= 50 else None
        ma50_prev = _mean(closes[-60:-10]) if len(closes) >= 60 else None
        trend_checks = [ma20 is not None and adj[t] > ma20, ma50 is not None and adj[t] > ma50,
                        ma50 is not None and ma50_prev is not None and ma50 > ma50_prev,
                        (rel or 0) > 0, (_ret(adj, t - 126, t) or 0) > 0, (_ret(adj, t - 252, t) or 0) > 0]
        prev_close = [x for x in s['close'][t - 20:t] if x is not None]
        trs = [max(h - lo, abs(h - pc), abs(lo - pc)) for h, lo, pc in
               zip(s['high'][t - 19:t + 1], s['low'][t - 19:t + 1], s['close'][t - 20:t])
               if h is not None and lo is not None and pc is not None]
        rep = as_of(panel['fund'].get(panel['corp'].get(code), []), day)
        yoy = lambda pair: ((pair[0] / pair[1] - 1) * 100) if pair and pair[0] is not None and pair[1] else None  # noqa: E731
        demand = yoy(rep['revenue']) if rep else None
        profit = yoy(rep['operating']) if rep and rep['operating'][1] and rep['operating'][1] > 0 else None
        ni = rep['net'][0] * ANNUALIZE[rep['reprt']] if rep and rep['net'][0] is not None else None
        equity = rep['equity'][2] if rep and rep['equity'][2] is not None else (rep['equity'][0] if rep else None)
        rev = rep['revenue'][0] if rep else None
        finance = (rep['ocf'] / rev * 100) if rep and rep['ocf'] is not None and rev else None
        last_year = str(int(day[:4]) - (1 if day[4:] >= '0401' else 2))
        dps = panel['dps'].get((panel['corp'].get(code), last_year))
        payout = (dps / c * 100) if dps is not None else None
        values = dict(demand=demand, profit=profit, value_ep=(ni / cap) if ni is not None else None,
                      value_bp=(equity / cap) if equity else None, finance=finance, payout=payout,
                      relative=rel * 100 if rel is not None else None, entry=entry,
                      trend=float(sum(trend_checks)),
                      breakout=float(prev_close and c >= max(prev_close)) if prev_close else None,
                      low_vol=(-2 * _mean(trs) / c) if len(trs) >= 10 else None,
                      liquidity=math.log(v20))
        codes.append(code)
        fwd.append(r)
        for k in ITEMS:
            fac[k].append(values[k])
        per = cap / ni if ni and ni > 0 else None
        raw_cur['demand'].append(demand)
        raw_cur['profit'].append(profit)
        raw_cur['value'].append(per)                    # PER — 아래에서 모집단 중앙값 대비 할인율로 바꾼다
        raw_cur['finance'].append(finance)
        raw_cur['payout'].append(payout)
        raw_cur['relative'].append(values['relative'])
        raw_cur['entry'].append(entry)
    mean_r = sum(fwd) / len(fwd) if fwd else 0
    excess = [x - mean_r for x in fwd]
    pers = sorted(p for p in raw_cur['value'] if p)
    med = pers[len(pers) // 2] if pers else None
    raw_cur['value'] = [((med - p) / med * 100) if p and med else None for p in raw_cur['value']]
    return codes, fac, excess, raw_cur


def rebalance_days(days: list[str]) -> list[int]:
    """매월 첫 거래일 인덱스(뒤로 HORIZON 거래일이 남아 있는 것만)."""
    out, seen = [], set()
    for i, d in enumerate(days):
        if d[:6] not in seen:
            seen.add(d[:6])
            if i + HORIZON < len(days):
                out.append(i)
    return out


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    run_id: str          # _PANEL 키
    cache: dict          # 캐시 DB 건수
    months: dict         # 앞·뒤 기간 월 수
    train: dict          # 앞 기간 항목별 IC 통계
    weights: dict        # derive_weights 결과
    test: dict           # 뒤 기간 검증 결과
    summary: dict        # 최종 요약


def check_node(state: AgentState) -> dict:
    """캐시 DB 가 있고 가격·재무 자료가 들어 있는지 센다."""
    if not DB_PATH.exists():
        return {'cache': dict(exists=False)}
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cache = dict(exists=True, **{t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
                                     for t in ('krx_day_done', 'krx_daily', 'dart_main', 'dart_cashflow',
                                               'dart_dividend')})
        cache['span'] = conn.execute('SELECT MIN(bas_dd), MAX(bas_dd) FROM krx_daily').fetchone()
    print(json.dumps(dict(cache=cache), ensure_ascii=False))
    return {'cache': cache}


def route_after_check(state: AgentState) -> str:
    """분기: 가격 자료가 없거나 재무 자료가 없으면 'insufficient', 아니면 'run'."""
    c = state.get('cache') or {}
    return 'run' if c.get('exists') and c.get('krx_daily') and c.get('dart_main') else 'insufficient'


def insufficient_node(state: AgentState) -> dict:
    """자료 부족이면 계산하지 않고 이유만 남긴다(수집 에이전트를 먼저 끝까지 돌려야 한다)."""
    return {'summary': dict(status='자료 부족 — collect_krx_dart_history_agent 수집을 먼저 마쳐야 함',
                            cache=state.get('cache'))}


def panel_node(state: AgentState) -> dict:
    """가격·재무 패널을 만들어 _PANEL 에 두고, 월별로 항목 원값·초과수익을 계산한다."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        panel = build_panel_data(conn)
    months = []
    for t in rebalance_days(panel['days']):
        codes, fac, excess, cur = factors_at(panel, t)
        if len(codes) >= MIN_STOCKS:
            months.append(dict(day=panel['days'][t], codes=codes, fac=fac, excess=excess, cur=cur))
    _PANEL[state['run_id']] = months
    train_n = sum(m['day'] < TRAIN_END for m in months)
    info = dict(train=train_n, test=len(months) - train_n,
                avg_stocks=round(sum(len(m['codes']) for m in months) / len(months), 1) if months else 0)
    print(json.dumps(dict(months=info), ensure_ascii=False))
    return {'months': info}


def _item_ics(months: list[dict], item: str) -> list[float]:
    """월별 항목 IC(값이 있는 종목만, MIN_STOCKS 미만 달은 제외)."""
    out = []
    for m in months:
        pairs = [(v, e) for v, e in zip(m['fac'][item], m['excess']) if v is not None and not math.isnan(v)]
        if len(pairs) >= MIN_STOCKS:
            ic = spearman([p[0] for p in pairs], [p[1] for p in pairs])
            if ic is not None:
                out.append(ic)
    return out


def train_node(state: AgentState) -> dict:
    """앞 기간 항목별 IC 통계(평균·t-값·양수 비율·표본 월 수)를 계산한다."""
    months = [m for m in _PANEL[state['run_id']] if m['day'] < TRAIN_END]
    return {'train': {k: series_stats(_item_ics(months, k)) for k in ITEMS}}


def weights_node(state: AgentState) -> dict:
    """앞 기간 통계로 A·B 각각 배점(합계 100)을 계산한다."""
    train = state['train']
    return {'weights': dict(A=derive_weights({k: train[k] for k in A_ITEMS}),
                            B=derive_weights({k: train[k] for k in B_ITEMS}))}


def _group_stats(months: list[dict], scores_of, threshold: float) -> dict:
    """월마다 점수 ≥ threshold 종목군의 평균 초과수익 − COST 를 모아 통계를 낸다(5종목 미만 달은 제외)."""
    vals = []
    for m in months:
        picked = [e for s, e in zip(scores_of(m), m['excess']) if s >= threshold]
        if len(picked) >= 5:
            vals.append(sum(picked) / len(picked) - COST)
    return series_stats(vals)


def _ic_of(months: list[dict], scores_of) -> dict:
    """월별 점수 IC 통계."""
    return series_stats([spearman(scores_of(m), m['excess']) for m in months])


def test_node(state: AgentState) -> dict:
    """앞 기간에서 통과선을 고르고, 뒤 기간에서 항목 부호·점수 IC·통과선 종목군 성과를 검증한다."""
    months = _PANEL[state['run_id']]
    train_m = [m for m in months if m['day'] < TRAIN_END]
    test_m = [m for m in months if m['day'] >= TRAIN_END]
    if len(train_m) < MIN_MONTHS or len(test_m) < MIN_MONTHS:
        return {'test': dict(status=f'월 수 부족(앞 {len(train_m)}, 뒤 {len(test_m)}, 최소 {MIN_MONTHS})')}
    result = {}
    for group, items in (('A', A_ITEMS), ('B', B_ITEMS)):
        w = {k: v['weight'] for k, v in state['weights'][group].items()}
        score = lambda m, w=w, items=items: composite({k: m['fac'][k] for k in items}, w)  # noqa: E731
        item_test = {k: series_stats(_item_ics(test_m, k)) for k in items}
        same_sign = {k: (state['train'][k]['mean'] or 0) * (item_test[k]['mean'] or 0) > 0 for k in items}
        if not any(w.values()):
            result[group] = dict(status='배점 받은 항목 없음 — 배점 근거 없음', item_test=item_test, same_sign=same_sign)
            continue
        table = {th: _group_stats(train_m, score, th) for th in THRESHOLDS}
        ok = [th for th, s in table.items() if s['t'] is not None and s['mean'] > 0 and s['t'] >= T_MIN]
        chosen = max(ok, key=lambda th: table[th]['t']) if ok else None
        result[group] = dict(item_test=item_test, same_sign=same_sign,
                             score_ic_train=_ic_of(train_m, score), score_ic_test=_ic_of(test_m, score),
                             threshold_train=table, threshold=chosen,
                             threshold_test=_group_stats(test_m, score, chosen) if chosen is not None else None,
                             threshold_status='통과선 근거 있음' if chosen is not None else '통과선 근거 없음(앞 기간 t≥3 없음)')
    keys = list(score_rules('000000').keys())
    current = lambda m: [sum(current_points(k, m['cur'][k][i]) for k in keys) for i in range(len(m['codes']))]  # noqa: E731
    result['current_A'] = dict(note='지금 사람이 정한 A 배점(금융 대체 지표 없음)으로 매긴 점수',
                               score_ic_train=_ic_of(train_m, current), score_ic_test=_ic_of(test_m, current),
                               pass75_train=_group_stats(train_m, current, 75),
                               pass75_test=_group_stats(test_m, current, 75),
                               pass70_test=_group_stats(test_m, current, 70))
    return {'test': result}


def summarize_node(state: AgentState) -> dict:
    """결과 JSON 을 저장하고 요약을 출력한다. 판단은 위 세 기준으로만 한다."""
    _PANEL.pop(state.get('run_id'), None)
    summary = dict(criteria=dict(t_min=T_MIN, horizon_days=HORIZON, cost_round_trip=COST, train_end=TRAIN_END,
                                 t_min_source='https://nber.org/papers/w20592'),
                   cache=state.get('cache'), months=state.get('months'), train=state.get('train'),
                   weights=state.get('weights'), test=state.get('test'),
                   not_tested=['손익비(과거 시점 목표가 없음)', '금융업 대체 지표(CET1 등 과거 자료 없음)', '코스닥'])
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    out = STATE_DIR / f"result_{datetime.now(KST).strftime('%Y%m%d_%H%M%S')}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    summary['saved'] = str(out.relative_to(ROOT)) if out.is_relative_to(ROOT) else str(out)  # 테스트는 임시 폴더
    print(json.dumps(dict(saved=summary['saved'], weights=state.get('weights'),
                          thresholds={g: (state.get('test') or {}).get(g, {}).get('threshold') for g in ('A', 'B')}),
                     ensure_ascii=False, default=str))
    return {'summary': summary}


# 캐시 확인 → (자료 부족 | 패널 → 앞 기간 IC → 배점 → 뒤 기간 검증 → 요약) 으로 분기한다.
def build_app(conn):
    """검증 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 한 곳:
      check_cache 뒤 — 가격·재무 캐시가 없으면 이유만 남기고 종료, 있으면 계산 단계로 간다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_cache', check_node)
    workflow.add_node('report_insufficient', insufficient_node)
    workflow.add_node('build_panel', panel_node)
    workflow.add_node('train_items', train_node)
    workflow.add_node('derive_weights', weights_node)
    workflow.add_node('test_validation', test_node)
    workflow.add_node('summarize', summarize_node)
    workflow.set_entry_point('check_cache')
    workflow.add_conditional_edges('check_cache', route_after_check,
                                   {'insufficient': 'report_insufficient', 'run': 'build_panel'})
    workflow.add_edge('report_insufficient', END)
    workflow.add_edge('build_panel', 'train_items')
    workflow.add_edge('train_items', 'derive_weights')
    workflow.add_edge('derive_weights', 'test_validation')
    workflow.add_edge('test_validation', 'summarize')
    workflow.add_edge('summarize', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> dict:
    """그래프를 한 번 실행한다(_PANEL 이 메모리에만 있어 중단 재개는 하지 않는다 — 매번 새 thread_id)."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    run_id = f'weights-{uuid4()}'
    config = {'configurable': {'thread_id': run_id}}
    with closing(sqlite3.connect(STATE_DIR / 'checkpoints.sqlite', check_same_thread=False)) as conn:
        result = build_app(conn).invoke({'run_id': run_id}, config)
    return result.get('summary') or {}


if __name__ == '__main__':
    main()
