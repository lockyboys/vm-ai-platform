"""stock_agent/score_backtest_korea20_agent.py 테스트 (2026-12-13).

외부 호출(KIS·DART) 없이 리밸런싱 일정, 미래 자료 누수 방지, 초과수익 계산,
스피어만 순위상관, 요약 통계, 잘못된 입력 거부, LangGraph 분기·그래프 구성을 검사한다.
"""
from __future__ import annotations

import sqlite3
import sys
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import score_backtest_korea20_agent as bt  # noqa: E402


def _bars(n: int, start: float = 100.0, step: float = 1.0, first=date(2024, 1, 2)) -> list[dict]:
    """테스트용 일봉: 하루씩 날짜를 늘리고 종가를 step 만큼 올린다."""
    return [dict(date=(first + timedelta(days=k)).isoformat(), close=start + step * k,
                 high=start + step * k + 1, low=start + step * k - 1, volume=1000.0)
            for k in range(n)]


# ---------------------------------------------------------------------------
# 리밸런싱 일정
# ---------------------------------------------------------------------------
def test_rebalance_points_excludes_future_and_maps_reports():
    """미래 시점은 빼고, 4/1 은 전년 사업보고서(11011)를 쓴다. day 는 ISO 문자열."""
    pts = bt.rebalance_points((2025,), date(2025, 9, 1))
    assert [p['day'] for p in pts] == ['2025-04-01', '2025-05-16', '2025-08-16']
    assert pts[0]['bsns_year'] == '2024' and pts[0]['reprt_code'] == '11011'
    assert pts[1]['bsns_year'] == '2025' and pts[1]['reprt_code'] == '11013'
    assert all(p['div_year'] == '2024' for p in pts)


@pytest.mark.parametrize('bad', [(), ['2025'], (2025.0,)])
def test_rebalance_points_rejects_invalid_years(bad):
    """잘못된 입력(빈 목록·문자열·실수)은 ValueError."""
    with pytest.raises(ValueError):
        bt.rebalance_points(bad, date(2026, 1, 1))


# ---------------------------------------------------------------------------
# 위치·초과수익
# ---------------------------------------------------------------------------
def test_index_on_or_after_skips_holiday_and_returns_none_past_end():
    bars = _bars(5)
    assert bt.index_on_or_after(bars, date(2024, 1, 1)) == 0      # 휴장일 → 다음 거래일
    assert bt.index_on_or_after(bars, date(2024, 1, 4)) == 2
    assert bt.index_on_or_after(bars, date(2025, 1, 1)) is None   # 자료 밖


def test_forward_excess_basic_and_out_of_range():
    stock = _bars(10, start=100, step=10)   # 100 → 150 (5봉 뒤)
    bench = _bars(10, start=100, step=0)    # 변화 없음
    assert bt.forward_excess(stock, bench, 0, 5) == pytest.approx(50.0)
    assert bt.forward_excess(stock, bench, 6, 5) is None          # 끝이 자료 밖


def test_forward_excess_rejects_bad_horizon():
    with pytest.raises(ValueError):
        bt.forward_excess(_bars(3), _bars(3), 0, 0)


def test_forward_excess_requires_same_dates():
    """벤치마크에 같은 날짜가 없으면 지어내지 않고 None."""
    stock = _bars(10)
    bench = _bars(10, first=date(2024, 1, 3))   # 하루 어긋남
    assert bt.forward_excess(stock, bench, 0, 5) is None


# ---------------------------------------------------------------------------
# 측정값 — 미래 자료 누수 방지, 가치 미확인, 금융지주 처리
# ---------------------------------------------------------------------------
def test_measure_at_uses_only_past_bars():
    """i 이후 봉을 바꿔도 측정값이 같아야 한다(미래 자료 누수 없음)."""
    bars, bench = _bars(100), _bars(100, step=0.5)
    a = bt.measure_at(bars, bench, 70, {}, False)
    changed = [dict(b) for b in bars]
    for b in changed[71:]:
        b['close'] *= 3
    assert bt.measure_at(changed, bench, 70, {}, False) == a
    assert a['relative'] is not None and a['entry'] is not None
    assert a['value'] is None                       # 과거 PER·PBR 은 지어내지 않는다


def test_measure_at_financial_marks_unconfirmed():
    fund = dict(revenue=[120.0, 100.0], operating=[30.0, 20.0], cashflow=10.0)
    m = bt.measure_at(_bars(100), _bars(100), 70, fund, True)
    assert m['demand'] is None and m['profit'] is None and m['finance'] is None


def test_measure_at_short_history_is_unconfirmed():
    """63거래일이 안 되면 상대강도는 None."""
    m = bt.measure_at(_bars(30), _bars(30), 25, {}, False)
    assert m['relative'] is None


# ---------------------------------------------------------------------------
# 순위상관·요약
# ---------------------------------------------------------------------------
def test_spearman_perfect_and_inverse_and_ties():
    xs = [1, 2, 3, 4, 5]
    assert bt.spearman(xs, [10, 20, 30, 40, 50]) == pytest.approx(1.0)
    assert bt.spearman(xs, [50, 40, 30, 20, 10]) == pytest.approx(-1.0)
    assert bt.spearman([1, 1, 2, 3, 4], [1, 1, 2, 3, 4]) == pytest.approx(1.0)


def test_spearman_insufficient_or_constant_returns_none():
    assert bt.spearman([1, 2, 3, 4], [1, 2, 3, 4]) is None            # 5쌍 미만
    assert bt.spearman([1, 2, None, 4, 5], [1, 2, 3, None, 5]) is None  # None 제거 후 3쌍
    assert bt.spearman([1, 1, 1, 1, 1], [1, 2, 3, 4, 5]) is None      # 상수


def test_spearman_rejects_length_mismatch():
    with pytest.raises(ValueError):
        bt.spearman([1, 2], [1])


def test_summarize_groups_and_excludes_missing_forward():
    obs = []
    for k in range(6):
        obs.append(dict(day='2025-04-01', stock=str(k), total=10 * k,
                        measured={key: float(k) for key in bt.ITEM_KEYS}, fwd=float(k)))
    obs.append(dict(day='2025-04-01', stock='x', total=90, measured={}, fwd=None))  # 제외 대상
    s = bt.summarize(obs)
    assert s['observations'] == 6 and s['dates'] == 1
    assert s['item_ic']['total']['mean_ic'] == pytest.approx(1.0)
    assert s['top_half']['mean'] > s['bottom_half']['mean']
    assert s['scaled_pass']['passed']['n'] == 0          # 최고 50점 < 60
    assert s['scaled_pass']['failed']['n'] == 6


def test_summarize_empty_is_safe():
    s = bt.summarize([])
    assert s['observations'] == 0 and s['top_half']['mean'] is None


# ---------------------------------------------------------------------------
# LangGraph 분기·그래프 구성
# ---------------------------------------------------------------------------
def test_route_after_keys_branches():
    assert bt.route_after_keys({'keys_ok': True}) == 'run'
    assert bt.route_after_keys({'keys_ok': False}) == 'missing'
    assert bt.route_after_keys({}) == 'missing'        # 상태가 비어도 조회하지 않는다


def test_build_app_has_expected_nodes():
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        nodes = set(bt.build_app(conn).get_graph().nodes)
    assert {'check_keys', 'report_missing_keys', 'fetch_benchmark', 'collect_price_history',
            'collect_krx_daily', 'collect_fundamentals', 'score_history',
            'summarize_results'} <= nodes


def test_missing_keys_path_runs_without_network(monkeypatch):
    """키가 없으면 외부 조회 노드를 타지 않고 '미설정' 요약으로 끝난다."""
    for name in bt.base.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)

    def _fail(*_a, **_k):  # 조회 노드가 호출되면 실패시킨다
        raise AssertionError('외부 조회가 호출되면 안 됩니다')

    monkeypatch.setattr(bt, 'fetch_bars_range', _fail)
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        app = bt.build_app(conn)
        result = app.invoke({'started_at': '2026-12-13T03:00:00+09:00'},
                            {'configurable': {'thread_id': 'test-missing'}})
    assert 'error' in result['summary']


# ---------------------------------------------------------------------------
# KRX 공식 Open API 대조 (2026-12-13 추가)
# ---------------------------------------------------------------------------
def test_krx_snapshot_filters_date_code_and_price():
    rows = [
        {'BAS_DD': '20250401', 'ISU_CD': '271560', 'TDD_CLSPRC': '119,900',
         'MKTCAP': '4740000000000', 'ACC_TRDVAL': '-'},
        {'BAS_DD': '20250331', 'ISU_CD': '032640', 'TDD_CLSPRC': '15840'},   # 다른 날짜 제외
        {'BAS_DD': '20250401', 'ISU_CD': '', 'TDD_CLSPRC': '100'},           # 코드 없음 제외
        {'BAS_DD': '20250401', 'ISU_CD': '000000', 'TDD_CLSPRC': '0'},       # 0원 제외
        'bad-row',                                                          # 잘못된 행 무시
    ]
    snap = bt.krx_snapshot(rows, '20250401')
    assert list(snap) == ['271560']
    assert snap['271560'] == dict(close=119900, mktcap=4740000000000, trdval=None)
    assert bt.krx_snapshot(None, '20250401') == {}                          # 잘못된 입력


def test_krx_status_cases():
    day = {'271560': dict(close=119900.0, mktcap=None, trdval=None)}
    assert bt.krx_status(119900.0, day, '271560') == '일치'
    assert bt.krx_status(59950.0, day, '271560').startswith('차이 있음')    # 수정주가 영향 가능
    assert bt.krx_status(119900.0, day, '032640') == '자료 없음'
    assert bt.krx_status(119900.0, None, '271560') == '미조회'


def test_krx_node_without_key_does_not_call(monkeypatch):
    """KRX 키가 없으면 호출하지 않고 '키 미설정'으로 넘긴다(백테스트는 계속)."""
    monkeypatch.delenv(bt.krx_openapi_probe.KEY_NAME, raising=False)

    def _fail(*_a, **_k):
        raise AssertionError('KRX 호출이 일어나면 안 됩니다')

    monkeypatch.setattr(bt.krx_openapi_probe, 'call', _fail)
    state = dict(bars={'271560': _bars(100)},
                 points=[dict(day='2024-01-05', bsns_year='2023', reprt_code='11011',
                              div_year='2023')])
    out = bt.krx_node(state)
    assert out == {'krx': {}, 'krx_note': '키 미설정'}


def test_krx_node_records_failure_without_inventing(monkeypatch):
    """KRX 가 401 을 주면 그 날짜는 krx 에 넣지 않고 failures 에 남긴다."""
    monkeypatch.setenv(bt.krx_openapi_probe.KEY_NAME, 'dummy')
    monkeypatch.setattr(bt.krx_openapi_probe, 'call',
                        lambda *_a, **_k: dict(ok=False, status=401, body=''))
    state = dict(bars={'271560': _bars(100)},
                 points=[dict(day='2024-01-05', bsns_year='2023', reprt_code='11011',
                              div_year='2023')])
    out = bt.krx_node(state)
    assert out['krx'] == {} and out['krx_note'] == '조회함'
    assert {f['stage'] for f in out['failures']} == {'krx'}
    assert len(out['failures']) == 2                     # 진입일·청산일 2개 날짜


# ---------------------------------------------------------------------------
# 1주 금액 점수(price_bonus) 별도 표시·합계 검증 (2026-12-13 추가)
# ---------------------------------------------------------------------------
def test_summarize_reports_price_bonus_separately_and_combined():
    """price_bonus 는 total 과 따로 IC 를 내고, total_with_price 기준 상·하위도 따로 낸다."""
    obs = []
    for k in range(6):
        # total 은 수익과 같은 방향, price_bonus 는 반대 방향으로 만들어 둘이 구분되는지 본다.
        obs.append(dict(day='2025-04-01', stock=str(k), total=10 * k, price_bonus=5 - k,
                        total_with_price=10 * k + 5 - k,
                        measured={key: float(k) for key in bt.ITEM_KEYS}, fwd=float(k)))
    s = bt.summarize(obs)
    assert s['item_ic']['total']['mean_ic'] == pytest.approx(1.0)
    assert s['item_ic']['price_bonus']['mean_ic'] == pytest.approx(-1.0)
    assert s['item_ic']['total_with_price']['mean_ic'] == pytest.approx(1.0)
    assert s['with_price']['top_half']['n'] == 3 and s['with_price']['bottom_half']['n'] == 3


def test_summarize_missing_price_bonus_is_unconfirmed():
    """잘못된·누락 입력: price_bonus 가 없는 관측치만 있으면 그 IC 는 None(미확인)."""
    obs = [dict(day='2025-04-01', stock=str(k), total=k,
                measured={}, fwd=float(k)) for k in range(6)]
    s = bt.summarize(obs)
    assert s['item_ic']['price_bonus']['mean_ic'] is None
