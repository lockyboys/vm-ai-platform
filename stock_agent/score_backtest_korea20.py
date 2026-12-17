# =============================================================================
# File Name   : stock_agent/score_backtest_korea20.py
# Purpose     : 한국 20종목 100점 채점표의 과거 성과 검증(백테스트) — 조회 전용
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : score_korea20_agent.py 의 7항목 채점을 과거 시점마다 다시 계산하고,
#               그 점수가 이후 63거래일(약 3개월) 시장 대비 초과수익과 관계가 있는지 본다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: "배점에 근거가 있냐" → 검증 스크립트)
# =============================================================================
"""한국 20종목 채점표 백테스트 (조회 전용, DB·발송·주문 없음).

왜 만드나
- pick-stocks 스코어카드의 배점(이익 20, 가치 20, …)과 통과선 75점은 검증 없이 정한 판단값이다.
- 이 스크립트는 '점수가 높았던 종목이 이후 실제로 시장보다 잘 됐는가'를 과거 자료로 확인한다.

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

★ 한계 (결과를 읽을 때 반드시 함께 볼 것)
- 가치 20점은 재현하지 않는다(미확인·0점). KIS 현재가 API 는 '지금'의 PER·PBR 만 주므로
  과거 시점 PER·PBR 을 지어낼 수 없다. 그래서 총점 최대치는 80점이다.
- 생존 편향: 대상 20종목은 2026-12 기준 대형주를 고른 목록이다. 과거에 망하거나 밀려난 종목이 빠져 있어
  결과가 실제보다 좋게 나올 수 있다.
- 표본이 작다(20종목 × 약 13시점). 통계적으로 확정된 결론이 아니라 '방향 확인' 수준이다.
- 배당은 수익률에 넣지 않는다(가격 수익률만). 수수료·세금도 빼지 않는다.
- 금융지주 3종목은 원본 에이전트와 같게 수요·이익·재무를 미확인(0점) 처리한다.
- 하드 제외(스킬 2-2)는 원본처럼 적용하지 않는다.

안전 원칙
- 조회만 한다. DB(common/database.py) 연결도 하지 않는다. 결과는 logs/ 아래 JSON 파일과 표준출력에만 남긴다.
- 인증키는 존재 여부(True/False)만 출력한다. 구하지 못한 값은 None(미확인)으로 두고 지어내지 않는다.
"""
from __future__ import annotations

import json
import os
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 원본 에이전트를 import 하면 .env·보호 secrets 에서 KIS·DART 키 이름만 환경변수로 올라온다.
# 채점 공식·DART 조회·KIS 조회는 복제하지 않고 원본 함수를 그대로 재사용한다(규칙 불일치 방지).
from stock_agent import score_korea20_agent as base  # noqa: E402
from stock_agent.global_stock_agent import LIMITS, score_rules  # noqa: E402

# ---------------------------------------------------------------------------
# 실행 설정 (실행기가 argv 를 넘기지 않으므로 상수로 둔다)
# ---------------------------------------------------------------------------
YEARS = (2023, 2024, 2025, 2026)  # 리밸런싱 연도 범위
HORIZON = 63                      # 앞으로 볼 거래일 수(약 3개월 = 다음 리밸런싱까지)
LOOKBACK_BARS = 64                # 상대강도 63거래일 계산에 필요한 과거 봉 수
SCALED_PASS = 60                  # 75점 × (80/100). 가치 20점을 뺀 최대 80점 기준 환산 통과선
ITEM_KEYS = ('demand', 'profit', 'value', 'finance', 'payout', 'relative', 'entry')
OUT_DIR = ROOT / 'logs' / 'score_backtest_korea20'

# 리밸런싱 일정: (월, 일, 보고서 연도 오프셋, 보고서 코드)
#   4/1 은 '전년' 사업보고서(11011), 나머지는 '당해' 분기·반기 보고서.
SCHEDULE = (
    (4, 1, -1, '11011'),   # 사업보고서 — 결산 후 90일(3/31) 제출 기한 다음 날
    (5, 16, 0, '11013'),   # 1분기보고서 — 45일(5/15) 기한 다음 날
    (8, 16, 0, '11012'),   # 반기보고서 — 45일(8/14) 기한 이후
    (11, 16, 0, '11014'),  # 3분기보고서 — 45일(11/14) 기한 이후
)


# ---------------------------------------------------------------------------
# 순수 함수 (외부 호출 없음 — tests/test_score_backtest_korea20.py 에서 검사)
# ---------------------------------------------------------------------------
def rebalance_points(years, today: date) -> list[dict]:
    """리밸런싱 시점 목록을 만든다.

    Args:
        years: 연도 목록(예: (2023, 2024)).
        today: 기준일. 이 날 이후의 시점은 아직 공시가 없으므로 뺀다.
    Returns:
        [{'day': date, 'bsns_year': 'YYYY', 'reprt_code': '1101x', 'div_year': 'YYYY'}, ...]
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
            points_.append(dict(day=when, bsns_year=str(year + offset), reprt_code=code,
                                div_year=str(year - 1)))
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
    """스피어만 순위상관. None 쌍은 버리고, 5쌍 미만이거나 한쪽이 모두 같은 값이면 None."""
    if len(xs) != len(ys):
        raise ValueError('xs 와 ys 길이가 달라야 할 이유가 없습니다(길이 불일치)')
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
    ic = {}
    for key in ITEM_KEYS + ('total',):
        per_day = []
        for rows in by_day.values():
            xs = [r['total'] if key == 'total' else r['measured'].get(key) for r in rows]
            value = spearman(xs, [r['fwd'] for r in rows])
            if value is not None:
                per_day.append(value)
        ic[key] = dict(dates=len(per_day),
                       mean_ic=round(statistics.fmean(per_day), 3) if per_day else None,
                       positive_share=(round(sum(v > 0 for v in per_day) / len(per_day), 3)
                                       if per_day else None))

    # 총점 상위 절반 vs 하위 절반 — 시점 안에서 나눠 시장 국면 차이를 줄인다.
    top, bottom = [], []
    for rows in by_day.values():
        ranked = sorted(rows, key=lambda r: r['total'], reverse=True)
        half = len(ranked) // 2
        top += [r['fwd'] for r in ranked[:half]]
        bottom += [r['fwd'] for r in ranked[len(ranked) - half:]]

    passed = [o['fwd'] for o in valid if o['total'] >= SCALED_PASS]
    failed = [o['fwd'] for o in valid if o['total'] < SCALED_PASS]
    return dict(observations=len(valid), dates=len(by_day), item_ic=ic,
                top_half=_group(top), bottom_half=_group(bottom),
                scaled_pass=dict(line=SCALED_PASS, passed=_group(passed), failed=_group(failed)))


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
    main = base.dart('fnlttSinglAcnt.json', dict(crtfc_key=key, corp_code=corp,
                                                 bsns_year=bsns_year, reprt_code=reprt_code,
                                                 fs_div='CFS'))
    for row in main.get('list') or []:
        name = (row.get('account_nm') or '').strip()
        this = base.number(row.get('thstrm_add_amount')) or base.number(row.get('thstrm_amount'))
        prev = base.number(row.get('frmtrm_add_amount')) or base.number(row.get('frmtrm_amount'))
        if name in base.REVENUE_NAMES and 'revenue' not in out:
            out['revenue'] = (this, prev)
        elif name in base.OPERATING_NAMES and 'operating' not in out:
            out['operating'] = (this, prev)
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


def run(today: date | None = None) -> dict:
    """전체 백테스트를 실행하고 요약을 돌려준다. JSON 한 줄씩 진행 상황을 출력한다."""
    today = today or datetime.now(base.KST).date()
    started = datetime.now(base.KST)
    print(json.dumps(dict(keys={n: bool(os.getenv(n)) for n in base.KEY_NAMES},
                          run_at_kst=started.strftime('%Y-%m-%d %H:%M:%S'),
                          years=list(YEARS), horizon_bars=HORIZON), ensure_ascii=False))
    points_ = rebalance_points(YEARS, today)
    start = points_[0]['day'] - timedelta(days=130)   # 상대강도 63거래일 + 여유
    end = today - timedelta(days=1)                     # 장중 봉 제외
    client, key = base._client(), os.getenv('DART_API_KEY', '')

    bench = fetch_bars_range(client, base.BENCH, start, end)
    print(json.dumps(dict(benchmark=base.BENCH, bars=len(bench),
                          first=bench[0]['date'] if bench else None,
                          last=bench[-1]['date'] if bench else None), ensure_ascii=False))

    observations, failures, dividends = [], [], {}
    for stock, name, corp, is_fin in base.TARGETS:
        try:
            bars = fetch_bars_range(client, stock, start, end)
        except Exception as exc:  # 한 종목 실패가 전체를 멈추지 않게 한다
            failures.append(dict(stock=stock, stage='bars', error=type(exc).__name__))
            continue
        for point in points_:
            i = index_on_or_after(bars, point['day'])
            if i is None:
                continue
            fundamentals = fetch_fundamentals(key, corp, point['bsns_year'], point['reprt_code'])
            div_key = (corp, point['div_year'])
            if div_key not in dividends:
                dividends[div_key] = fetch_dividend(key, corp, point['div_year'])
            fundamentals['dividend_per_share'] = dividends[div_key]
            measured = measure_at(bars, bench, i, fundamentals, is_fin)
            scores = score_measured(stock, measured)
            observations.append(dict(day=point['day'].isoformat(), stock=stock, name=name,
                                     entry_date=bars[i]['date'], total=sum(scores),
                                     scores=scores, measured=measured,
                                     fwd=forward_excess(bars, bench, i, HORIZON)))
        print(json.dumps(dict(stock=stock, name=name, bars=len(bars),
                              observations=sum(o['stock'] == stock for o in observations)),
                         ensure_ascii=False))

    summary = summarize(observations)
    summary.update(run_at_kst=started.strftime('%Y-%m-%d %H:%M:%S'),
                   period=[points_[0]['day'].isoformat(), points_[-1]['day'].isoformat()],
                   failures=failures,
                   caveats=['가치 20점 미재현(과거 PER·PBR 없음) → 총점 최대 80점, 통과선 60점 환산',
                            '생존 편향: 2026-12 기준 대형주 20종목',
                            '표본 작음: 방향 확인 수준',
                            '배당·수수료·세금 미반영(가격 수익률)',
                            '금융지주 3종목 수요·이익·재무 미확인(0점)',
                            '하드 제외 미적용'])
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUT_DIR / f"result_{started.strftime('%Y%m%d_%H%M%S')}.json"
    out_file.write_text(json.dumps(dict(summary=summary, observations=observations),
                                   ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    print(json.dumps(dict(summary=summary, saved=str(out_file.relative_to(ROOT))),
                     ensure_ascii=False, default=str))
    return summary


if __name__ == '__main__':
    run()
