"""stock_agent/stock_orchestrator_agent.py 테스트 (2026-12-13).

외부 호출(KIS·DART·KRX·텔레그램) 없이 A 판정, 보유 점검, 백테스트 요일 분기, 보고서 길이,
그래프 구성·분기, 키 미설정 경로, 잘못된 입력 처리를 검사한다.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import stock_orchestrator_agent as orch  # noqa: E402


def _result(code, name, total, close=10000.0, unknown=False):
    """score_korea20_agent 결과 1건과 같은 형식."""
    ev = [dict(항목='환원', 값='미확인' if unknown else 2.0, 점수=0, 만점=10)]
    return dict(stock=code, name=name, total=total, close=close, price_bonus=5,
                evidence=ev, krx_check=dict(status='일치'))


# ---------------------------------------------------------------------------
# A 판정
# ---------------------------------------------------------------------------
def test_judge_pick_a_statuses_and_allocation():
    rows = orch.judge_pick_a([_result('271560', '오리온', 78), _result('032640', 'LG유플러스', 74),
                              _result('086790', '하나금융지주', 80), _result('042660', '한화오션', 76,
                                                                         unknown=True)])
    by = {r['name']: r for r in rows}
    assert by['오리온']['status'] == '조건부 통과'
    assert orch.HARD_EXCLUSION_UNCHECKED in by['오리온']['reasons']
    assert by['LG유플러스']['status'] == '점수 미달'
    assert by['하나금융지주']['status'].startswith('근거 부족')        # 금융지주는 통과시키지 않음
    assert '미확인 항목: 환원' in by['한화오션']['reasons']
    assert by['오리온']['allocation_krw'] == 350000                     # 2건 → min(35%, 50%)


def test_judge_pick_a_caps_at_five():
    rows = orch.judge_pick_a([_result(f'{k:06d}', f'종목{k}', 90 - k) for k in range(7)])
    assert sum(r['status'] == '조건부 통과' for r in rows) == 5
    assert sum(r['status'] == '건수 초과' for r in rows) == 2
    assert all(r['allocation_krw'] == 200000 for r in rows if r['status'] == '조건부 통과')


def test_judge_pick_a_invalid_input():
    assert orch.judge_pick_a(None) == []


# ---------------------------------------------------------------------------
# 보유 점검
# ---------------------------------------------------------------------------
HOLD = [dict(account='A', market='KR', code='028670', name='팬오션', qty=240, avg_price=5130),
        dict(account='B', market='KR', code='086790', name='하나금융지주', qty=6, avg_price=62786),
        dict(account='A', market='KR', code='139130', name='iM금융지주', qty=20, avg_price=15130),
        dict(account='A', market='US', code='SPY', name='SPY', qty=2.838, avg_price=684.88)]


def test_holdings_review_pnl_weight_flags():
    rows = orch.holdings_review(HOLD, {'028670': 5460, '086790': 114000, '139130': 15500,
                                       'SPY': 700.0}, 1_000_000, usd_krw=1400.0)
    by = {r['code']: r for r in rows}
    assert by['028670']['pnl_pct'] == pytest.approx(6.43, abs=0.01)
    assert by['028670']['weight_pct'] == pytest.approx(131.0, abs=0.1)
    assert any('초과' in f for f in by['028670']['flags'])
    assert any('은행지주 2종목 합산' in f for f in by['086790']['flags'])
    assert by['SPY']['pnl_pct'] == pytest.approx(2.21, abs=0.01)          # 달러 기준 손익
    assert by['SPY']['weight_pct'] == pytest.approx(700 * 1400 * 2.838 / 1_000_000 * 100, abs=0.1)


def test_holdings_review_us_without_fx_is_unconfirmed():
    """환율을 못 받으면 미국 종목 손익은 계산하되 원화 비중은 '환율 미확인'."""
    rows = orch.holdings_review(HOLD[3:], {'SPY': 700.0}, 1_000_000, usd_krw=None)
    assert rows[0]['pnl_pct'] is not None and rows[0]['weight_pct'] is None
    assert any('환율 미확인' in f for f in rows[0]['flags'])


def test_holdings_review_missing_price_is_unconfirmed():
    rows = orch.holdings_review(HOLD[:1], {}, 1_000_000)
    assert rows[0]['pnl_pct'] is None and '시세 미확인' in rows[0]['flags']


def _closes(values):
    return [dict(date=f'2026-01-{i:02d}', close=v, high=v, low=v, volume=1) for i, v in enumerate(values)]


def test_judge_holding_rules():
    base_row = dict(code='X', name='X', pnl_pct=5.0)
    rising = _closes([100 + i for i in range(70)])                          # 계속 상승
    falling = _closes([200 - i for i in range(70)])                         # 계속 하락
    dip = _closes([100 + i for i in range(69)] + [150])                     # 20일선 이탈(50일선 위)
    assert orch.judge_holding(base_row, rising)['verdict'] == '보유'
    assert orch.judge_holding(base_row, falling)['verdict'] == '정리 검토'
    assert orch.judge_holding(base_row, dip)['verdict'] == '축소 검토'


def test_judge_holding_short_history_and_big_gain_and_note():
    out = orch.judge_holding(dict(code='X', pnl_pct=81.56), _closes([1.0] * 10), '메모')
    assert out['verdict'] == '판정 보류(일봉 부족)'
    assert any('스킬 3-1' in r for r in out['reasons']) and out['reasons'][-1] == '메모'
    assert orch.judge_holding(dict(code='X'), None)['verdict'] == '판정 보류(일봉 부족)'   # 잘못된 입력


def test_condition_notes():
    notes = orch.condition_notes([dict(stock='032640', evidence=[dict(항목='수요', 값=-1.06)])])
    assert '회복 미확인' in notes['032640']
    assert '미확인' in notes['139130'] and '미확인' in notes['KIM']
    assert orch.condition_notes(None)['032640' if False else 'KIM']                  # None 입력 안전
    up = orch.condition_notes([dict(stock='032640', evidence=[dict(항목='수요', 값=2.5)])])
    assert '회복 확인' in up['032640']


def test_fx_and_us_routes_registered():
    """환율·해외 일봉 경로가 조회 허용 목록에 있어야 kis_get 이 막지 않는다."""
    routes = orch.scorer.SETTINGS['kis_routes']
    assert routes['US_PRICE_DETAIL'] == ('/uapi/overseas-price/v1/quotations/price-detail', 'HHDFS76200200')
    assert routes['US'][1] == 'HHDFS76240000'


def test_fetch_usd_krw_parses_and_rejects_bad(monkeypatch):
    monkeypatch.setattr(orch.scorer, 'kis_get', lambda *a, **k: {'output': {'t_rate': '1,401.50'}})
    assert orch.fetch_usd_krw(None, 'SPY', 'AMS') == pytest.approx(1401.5)
    monkeypatch.setattr(orch.scorer, 'kis_get', lambda *a, **k: {'output': {'t_rate': ''}})
    assert orch.fetch_usd_krw(None, 'SPY', 'AMS') is None                    # 지어내지 않음


@pytest.mark.parametrize('bad', [0, -1, None])
def test_holdings_review_rejects_bad_total(bad):
    with pytest.raises(ValueError):
        orch.holdings_review(HOLD, {}, bad)


def test_holdings_file_is_valid():
    """실제 holdings.json 이 읽히고 계좌번호 같은 키가 없다."""
    data = json.loads(orch.HOLDINGS_FILE.read_text(encoding='utf-8'))
    assert len(data['holdings']) == 10 and data['account_total_krw'] > 0
    assert all('account_no' not in h for h in data['holdings'])


# ---------------------------------------------------------------------------
# 백테스트 요일·보고서
# ---------------------------------------------------------------------------
def test_should_backtest_weekly():
    monday = date(2026, 12, 14)
    assert orch.should_backtest(monday, None) is True
    assert orch.should_backtest(monday, '2026-W51') is False             # 이번 주 이미 실행
    assert orch.should_backtest(date(2026, 12, 15), None) is False       # 화요일


def test_build_report_fits_one_message():
    picks = orch.judge_pick_a([_result(f'{k:06d}', f'종목{k}', 70 + k) for k in range(20)])
    hold = orch.holdings_review(HOLD, {'028670': 5460}, 6_085_279)
    report = orch.build_report('2026-12-14 08:20:00', picks, hold * 3,
                               {'observations': 200, 'item_ic': {'total': {'mean_ic': 0.05}}},
                               {'일치': 20})
    assert len(report) <= orch.CHUNK_LIMIT
    assert '[A 조건부 통과 — 하드 제외 미확인]' in report and '[보유 종목 점검]' in report
    assert '[주간 백테스트]' in report


def test_build_report_empty_inputs():
    report = orch.build_report('2026-12-14 08:20:00', [], [], None, {})
    assert '[A 통과 없음 — 현금 보유]' in report and '[KRX 종가 대조] 대상 없음' in report


# ---------------------------------------------------------------------------
# 그래프
# ---------------------------------------------------------------------------
def test_routes_with_flags(monkeypatch):
    """2026-12-13 사용자 요청으로 저장·발송이 켜져 있다. 플래그 조합별 분기를 확인한다."""
    assert orch.SAVE_TO_DB is True and orch.SEND_TELEGRAM is True
    assert orch.route_after_keys({'keys_ok': False}) == 'missing'
    assert orch.route_after_keys({'keys_ok': True}) == 'run'
    assert orch.route_after_report({}) == 'save'
    assert orch.route_after_save({}) == 'send'
    monkeypatch.setattr(orch, 'SAVE_TO_DB', False)
    assert orch.route_after_report({}) == 'send'
    monkeypatch.setattr(orch, 'SEND_TELEGRAM', False)
    assert orch.route_after_report({}) == 'end'                         # 둘 다 끄면 미리보기
    assert orch.route_after_save({}) == 'end'


def test_build_app_nodes():
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        nodes = set(orch.build_app(conn).get_graph().nodes)
    assert {'check_keys', 'report_missing_keys', 'score_korea', 'judge_pick_a', 'check_holdings',
            'run_backtest', 'build_report', 'save_triple', 'send_telegram'} <= nodes


# ---------------------------------------------------------------------------
# 3중 저장 — 등록 Attribute 와 문서 키 일치, 등록 에이전트 상수 일치, 기존 save_triple 기본값 유지
# ---------------------------------------------------------------------------
def test_document_keys_match_registered_attributes():
    from stock_agent import register_stock_orchestrator_object_agent as reg
    state = dict(started_at='2026-12-14T08:20:00+09:00', run_date='2026-12-14', picks=[],
                 holdings=[], krx_summary={'일치': 20}, report='본문')
    doc = orch.build_document(state)
    registered = {a[0] for a in reg.ATTRIBUTES}
    # save_triple 이 채우는 키(_id·링크 3키·감사 필드)와 발송 기록 키를 더해도 모두 등록돼 있어야 한다.
    filled_later = {'_id', 'mongodb_database_id', 'mongodb_collection_id', 'mongodb_document_master_id',
                    'created_dt', 'created_by', 'client_ip', 'program_id',
                    'sent_message_ids', 'sent_at_kst', 'updated_dt', 'updated_by'}
    assert set(doc) | filled_later <= registered
    assert all(len(a) == 7 for a in reg.ATTRIBUTES)                      # 원본과 같은 튜플 형식


def test_register_agent_has_own_graph_and_nodes_configure(monkeypatch):
    """등록 에이전트가 자체 build_app 을 갖고, 각 노드가 원본 함수 호출 전에 상수를 맞추는지 확인."""
    import importlib
    from stock_agent import register_stock_orchestrator_object_agent as reg
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        nodes = set(reg.build_app(conn).get_graph().nodes)
    assert {'inspect_repository', 'report_preview', 'sync_attributes', 'fix_entity_identifier',
            'issue_identifiers', 'insert_repository_rows', 'verify_registration'} <= nodes
    assert reg.build_app.__module__ == reg.__name__                     # 원본 build_app 을 빌려 쓰지 않음
    importlib.reload(reg.base)                                          # 원본 상수로 되돌린 뒤
    seen = {}
    monkeypatch.setattr(reg.base, 'preview_node',
                        lambda state: seen.update(code=reg.base.OBJECT_CODE) or {})
    reg.preview_node({})                                                # 노드가 configure 후 호출해야 함
    assert seen['code'] == orch.OBJECT_CODE
    importlib.reload(reg.base)


def test_register_agent_rejects_nothing_on_import():
    """잘못된 입력 방지: 모듈 import 만으로는 원본 상수가 바뀌지 않는다(실행 시점에만 바뀜)."""
    import importlib
    from stock_agent import register_korea_score_object_agent as base
    importlib.reload(base)
    assert base.OBJECT_CODE == 'MONGODB_STOCK_KOREA_DAILY_SCORE'


def test_register_agent_constants_match_orchestrator():
    from stock_agent import register_stock_orchestrator_object_agent as reg
    assert reg.COLLECTION_NAME == orch.COLLECTION
    assert reg.OBJECT_CODE == orch.OBJECT_CODE
    reg.configure()
    try:
        assert reg.base.OBJECT_CODE == orch.OBJECT_CODE
        assert reg.base.COLLECTION_NAME == orch.COLLECTION
        assert reg.base.ATTRIBUTES is reg.ATTRIBUTES
    finally:
        # 다른 테스트에 영향이 없도록 원본 값으로 되돌린다.
        import importlib
        importlib.reload(reg.base)


def test_save_triple_defaults_unchanged():
    """기존 korea_daily_report_agent 동작이 바뀌지 않았는지: 기본값이 원래 상수다."""
    import inspect
    from stock_agent import korea_daily_report_agent as kr
    params = inspect.signature(kr.save_triple).parameters
    assert params['collection'].default == kr.COLLECTION == 'stock_korea_daily_score'
    assert params['object_code'].default == kr.OBJECT_CODE
    assert params['program_id'].default == kr.PROGRAM_ID


def test_save_failure_stops_before_send(monkeypatch):
    """저장이 실패하면(미등록 등) 예외로 멈추고 발송 노드로 가지 않는다."""
    import stock_agent.korea_daily_report_agent as kr
    monkeypatch.setattr(kr, 'save_triple',
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError('sp_object 등록이 먼저 필요하다')))
    state = dict(started_at='2026-12-14T08:20:00+09:00', run_date='2026-12-14', picks=[],
                 holdings=[], report='본문')
    with pytest.raises(RuntimeError):
        orch.save_node(state)


def test_missing_keys_path_has_no_network(monkeypatch):
    for name in orch.scorer.KEY_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(orch.scorer, 'main', lambda: (_ for _ in ()).throw(AssertionError('호출 금지')))
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        out = orch.build_app(conn).invoke({'started_at': '2026-12-14T08:20:00+09:00',
                                           'run_date': '2026-12-14'},
                                          {'configurable': {'thread_id': 't-missing'}})
    assert '미설정' in out['report']
