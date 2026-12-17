"""collect_krx_dart_history_agent · score_weight_validation_agent 테스트 (2026-12-13).

외부 호출(KRX·DART) 없이 순수 함수, 잘못된 입력, 그래프 구성, 자료 부족 분기, 작은 가짜 캐시로 끝까지 도는지 검사한다.
"""
from __future__ import annotations

import io
import math
import random
import sqlite3
import sys
import zipfile
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import collect_krx_dart_history_agent as col  # noqa: E402
from stock_agent import score_weight_validation_agent as val  # noqa: E402


# --- 수집 에이전트 순수 함수 ---------------------------------------------------
def test_krx_row_parses_and_rejects_bad():
    row = dict(BAS_DD='20261211', ISU_CD='005930', ISU_NM='삼성전자', TDD_OPNPRC='1', TDD_HGPRC='2',
               TDD_LWPRC='1', TDD_CLSPRC='179,500', ACC_TRDVOL='10', ACC_TRDVAL='20', MKTCAP='30', LIST_SHRS='40')
    assert col.krx_row(row)[:3] == ('20261211', '005930', '삼성전자') and col.krx_row(row)[6] == 179500.0
    assert col.krx_row(dict(ISU_CD='', TDD_CLSPRC='1')) is None
    assert col.krx_row(dict(ISU_CD='1', TDD_CLSPRC='-')) is None


def test_calendar_days_and_batches():
    assert col.calendar_days(date(2015, 1, 1), date(2015, 1, 3)) == ['20150101', '20150102', '20150103']
    assert col.batches(list(range(5)), 2) == [[0, 1], [2, 3], [4]]
    with pytest.raises(ValueError):
        col.batches([1], 0)


def test_parse_corp_table_keeps_listed_only():
    xml = ('<result><list><corp_code>1</corp_code><stock_code>005930</stock_code><corp_name>a</corp_name></list>'
           '<list><corp_code>2</corp_code><stock_code> </stock_code></list></result>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('CORPCODE.xml', xml)
    assert col.parse_corp_table(buf.getvalue()) == [('005930', '1', 'a')]


def test_main_cashflow_dividend_parsers():
    rows = [dict(corp_code='C1', account_nm='매출 액', fs_div='CFS', thstrm_amount='10', thstrm_add_amount='30',
                 frmtrm_amount='9', frmtrm_add_amount='27'),
            dict(stock_code='005930', account_nm='영업이익', fs_div='CFS', thstrm_amount='1')]
    out = col.main_rows(rows, {'005930': 'C2'}, '2026', '11014')
    assert out[0][:5] == ('C1', '2026', '11014', 'CFS', '매출액') and out[1][0] == 'C2'
    assert col.cashflow_value([dict(account_nm='영업활동 현금흐름', thstrm_amount='5')]) == 5.0
    assert col.cashflow_value(None) is None
    assert col.dividend_value([dict(se='주당 현금배당금(원)', stock_knd='보통주', thstrm='1,000')]) == 1000.0
    assert col.dividend_value([dict(se='주당 현금배당금(원)', stock_knd='우선주', thstrm='5')]) is None


def test_budget_and_done_marks(tmp_path):
    with closing(col.open_db(tmp_path / 'c.sqlite')) as conn:
        assert col.used(conn, 'krx') == 0
        col.spend(conn, 'krx', 3)
        col.spend(conn, 'krx')
        assert col.used(conn, 'krx') == 4
        assert not col.is_done(conn, 'main', 'k')
        col.mark_done(conn, 'main', 'k', 'ok')
        assert col.is_done(conn, 'main', 'k')


def test_collector_graph_and_missing_keys(tmp_path, monkeypatch):
    monkeypatch.delenv('KRX_AUTH_KEY', raising=False)
    monkeypatch.delenv('DART_API_KEY', raising=False)
    with closing(sqlite3.connect(tmp_path / 'g.sqlite', check_same_thread=False)) as conn:
        app = col.build_app(conn)
        assert {'collect_krx_days', 'collect_corp_codes', 'collect_dart_main', 'collect_dart_cashflow',
                'collect_dart_dividend', 'summarize'} <= set(app.get_graph().nodes)
        out = app.invoke({'started_at': 'x'}, {'configurable': {'thread_id': 't'}})
    assert out['summary']['status'].startswith('키 미설정')
    assert col.route_continue({'stopped': 'collect_krx_days'}) == 'stop'
    assert col.route_continue({}) == 'next'


# --- 검증 에이전트 순수 함수 ---------------------------------------------------
def test_rank_and_spearman():
    assert val.rank_avg([10, 20, 20, 5]) == [2.0, 3.5, 3.5, 1.0]
    assert val.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert val.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert val.spearman([1, 1, 1], [1, 2, 3]) is None              # 상수
    assert val.spearman([1, 2], [1, 2]) is None                    # 3개 미만
    assert val.spearman([1, 2, 3], [1, 2]) is None                 # 길이 다름


def test_series_stats():
    s = val.series_stats([0.1, 0.1, 0.1, 0.2])
    assert s['n'] == 4 and s['t'] is not None and s['t'] > 3 and s['hit'] == 1.0
    assert val.series_stats([])['t'] is None
    assert val.series_stats([0.1])['t'] is None


def test_derive_weights_uses_t_min_and_sums_to_100():
    train = dict(a=dict(mean=0.03, t=4.0), b=dict(mean=0.01, t=3.1), c=dict(mean=0.05, t=2.9),
                 d=dict(mean=-0.04, t=-3.5), e=dict(mean=None, t=None))
    w = val.derive_weights(train)
    assert w['a']['weight'] + w['b']['weight'] == 100 and w['a']['weight'] == 75
    assert w['c'] == dict(status='유의하지 않음(배점 0)', weight=0)       # t 2.9 < 3
    assert w['d']['status'] == '역방향 유의(배점 0)' and w['e']['weight'] == 0
    assert all(v['weight'] == 0 for v in val.derive_weights(dict(x=dict(mean=0.1, t=1.0))).values())


def test_pct_ranks_and_composite():
    assert val.pct_ranks([1.0, None, 3.0]) == [0.0, 0.0, 1.0]
    assert val.composite({'a': [1, 2, 3], 'b': [3, 2, 1]}, {'a': 60, 'b': 40}) == [40.0, 50.0, 60.0]


def test_current_points_and_availability_and_split():
    assert val.current_points('demand', 25) == 15 and val.current_points('demand', None) == 0
    assert val.current_points('demand', -5) == 0 and val.current_points('nope', 1) == 0
    assert val.availability('2025', '11011') == '20260401' and val.availability('2026', '11014') == '20261115'
    adj = val.split_adjusted([100.0, 102.0, 51.0, 52.0], [10, 10, 20, 20])   # 2:1 분할
    assert adj[2] == pytest.approx(102.0) and adj[3] == pytest.approx(104.0)
    assert val.split_adjusted([None, 10.0], [None, 1]) == [None, 10.0]


def test_rebalance_days_first_trading_day_each_month():
    days = ['20220103', '20220104', '20220201', '20220202', '20220301']
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(val, 'HORIZON', 1)
        assert val.rebalance_days(days) == [0, 2]


def test_validation_insufficient_path(tmp_path, monkeypatch):
    monkeypatch.setattr(val, 'DB_PATH', tmp_path / 'none.sqlite')
    with closing(sqlite3.connect(tmp_path / 'g.sqlite', check_same_thread=False)) as conn:
        app = val.build_app(conn)
        assert {'build_panel', 'train_items', 'derive_weights', 'test_validation'} <= set(app.get_graph().nodes)
        out = app.invoke({'run_id': 'r'}, {'configurable': {'thread_id': 'r'}})
    assert out['summary']['status'].startswith('자료 부족')


def test_validation_end_to_end_on_synthetic_cache(tmp_path, monkeypatch):
    """가짜 캐시(60종목 × 약 4년): 'relative'가 다음 달 수익을 예측하도록 만들면 배점을 받는지 본다."""
    random.seed(7)
    db = tmp_path / 'h.sqlite'
    with closing(col.open_db(db)) as conn:
        day, prices = date(2018, 1, 1), {f'{i:06d}': 10000.0 for i in range(60)}
        drift = {k: (i - 30) / 3000 for i, k in enumerate(prices)}     # 종목마다 꾸준한 추세 → 모멘텀이 유지됨
        while day < date(2022, 1, 1) + timedelta(days=760):
            if day.weekday() < 5:
                d = day.strftime('%Y%m%d')
                for k in prices:
                    prices[k] *= 1 + drift[k] + random.gauss(0, 0.01)
                    p = prices[k]
                    conn.execute('INSERT INTO krx_daily VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                                 (d, k, k, p, p * 1.01, p * 0.99, p, 1e5, 5e9, 5e11, 1e6))
                conn.execute('INSERT INTO krx_day_done VALUES (?,?)', (d, 60))
            day += timedelta(days=1)
        conn.execute("INSERT INTO dart_main VALUES ('C','2018','11011','CFS','매출액',1,1,1,1)")
        conn.commit()
    monkeypatch.setattr(val, 'DB_PATH', db)
    monkeypatch.setattr(val, 'TRAIN_END', '20220101')
    monkeypatch.setattr(val, 'STATE_DIR', tmp_path / 'out')
    with closing(sqlite3.connect(tmp_path / 'g.sqlite', check_same_thread=False)) as conn:
        out = val.build_app(conn).invoke({'run_id': 'e2e'}, {'configurable': {'thread_id': 'e2e'}})
    s = out['summary']
    assert s['months']['train'] >= 24 and s['months']['test'] >= 24
    assert s['weights']['A']['relative']['weight'] > 0                     # 예측력 있는 항목은 배점
    assert s['weights']['A']['demand']['weight'] == 0                      # 자료 없는 항목은 0
    assert s['test']['A']['same_sign']['relative'] is True
    assert (tmp_path / 'out').exists() and not val._PANEL                   # 결과 저장·메모리 정리
    assert math.isfinite(s['test']['A']['score_ic_test']['mean'])
