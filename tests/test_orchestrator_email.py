"""stock_orchestrator_agent 메일용 상세 보고서 테스트 (2026-12-13).

사용자 요청: 메일은 텔레그램보다 자세한 근거·조치 조건, 근거는 메일 아래쪽, '오늘의 주식 공부' 1주제
(common_function.web_search). 외부 호출 없이 search_fn 대역으로 검사한다.
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import stock_orchestrator_agent as orch  # noqa: E402


def _bars(closes):
    return [dict(date=f'2026-01-{i:02d}', close=c) for i, c in enumerate(closes, 1)]


def _holding(verdict_closes, pnl=5.0, market='KR', note=None):
    row = dict(account='a', market=market, code='X', name='테스트<b>', qty=1, avg_price=100,
               price=verdict_closes[-1], pnl_pct=pnl, weight_pct=10.0, flags=['경고1'])
    return orch.judge_holding(row, _bars(verdict_closes), note)


def test_judge_holding_keeps_moving_average_values():
    h = _holding([100.0] * 60)
    assert set(h['ma']) == {'close', 'ma20', 'ma50', 'ma50_10d_ago'}
    assert h['ma']['ma20'] == 100.0


def test_action_condition_by_verdict():
    falling = [200 - i for i in range(70)]                  # 하락 추세 → 정리 검토
    assert '50일선' in orch.action_condition(_holding(falling))
    keep = _holding([100.0 + i for i in range(70)])          # 상승 추세 → 보유
    assert keep['verdict'] == '보유' and '20일선' in orch.action_condition(keep)
    big = _holding([100.0 + i for i in range(70)], pnl=80)
    assert '안전선' in orch.action_condition(big)
    assert '판정 보류' in orch.action_condition(orch.judge_holding(dict(market='KR'), [], None))


def test_pick_learning_topic_rotates_daily():
    a, b = orch.pick_learning_topic(date(2026, 12, 13)), orch.pick_learning_topic(date(2026, 12, 14))
    assert a != b and a in orch.LEARNING_TOPICS


def test_fetch_learning_links_success_and_failure():
    ok = orch.fetch_learning_links('PER', search_fn=lambda q, n: {'results': [
        {'title': 't', 'url': 'https://example.com/per', 'content': 'c'}]})
    assert ok['error'] is None and ok['links'][0]['url'] == 'https://example.com/per'

    def boom(q, n):
        raise RuntimeError('no key')
    bad = orch.fetch_learning_links('PER', search_fn=boom)
    assert bad['links'] == [] and bad['error'].startswith('웹 검색 불가')


def test_fetch_learning_links_drops_sns_and_cleans_text():
    """재현(2026-12-13 메일): x.com 글과 '# Post' 같은 마크다운 잔재가 그대로 실렸다."""
    raw = {'results': [
        {'title': '펭귄 on X: 긴 제목' * 20, 'url': 'https://x.com/a/status/1', 'content': 'sns'},
        {'title': 'TIKR', 'url': 'https://www.tikr.com/ko/blog/cf', 'content': '# 5분 분석\n\n### 영업활동\n본문 내용'},
        {'title': 'FB', 'url': 'https://m.facebook.com/p', 'content': 'fb'},
        {'title': '매경', 'url': 'https://www.mk.co.kr/dic', 'content': '- ### 미래현금흐름\n설명'}]}
    out = orch.fetch_learning_links('영업현금흐름', search_fn=lambda q, n: raw)
    assert [x['url'] for x in out['links']] == ['https://www.tikr.com/ko/blog/cf', 'https://www.mk.co.kr/dic']
    assert out['links'][0]['content'] == '5분 분석 영업활동 본문 내용' and '#' not in out['links'][1]['content']
    assert all(len(x['title']) <= 80 for x in out['links'])


def test_email_order_detail_and_escape():
    results = [dict(stock='032640', name='LG유플러스', total=74, per=12.8, pbr=0.74, price_date='2026-12-11',
                    scores=[0, 20, 20, 12, 8, 10, 4],
                    evidence=[dict(항목='수요', 지표='매출 증가율', 값=-1.06, 점수=0, 만점=15, 출처='DART')])]
    picks = [dict(stock='032640', name='LG유플러스', total=74, close=15460.0, status='점수 미달')]
    holdings = [_holding([200 - i for i in range(70)], note='조건 확인 문구')]
    learning = dict(topic=orch.LEARNING_TOPICS[0], links=[dict(title='링크', url='https://e.com', content='내용')],
                    error=None)
    body = orch.build_email_html('2026-12-13 08:13:00', results, picks, holdings, {'일치': 20}, learning)
    order = [body.index(s) for s in ('요약', 'A. 종목 선별', 'C. 보유 종목 점검', '오늘의 주식 공부', '<h3>근거</h3>')]
    assert order == sorted(order)                                   # 근거는 맨 아래
    assert '0/20/20/12/8/10/4' in body and '조건 확인 문구' in body and '50일선' in body
    assert '테스트&lt;b&gt;' in body and '테스트<b>' not in body      # HTML 이스케이프
    assert 'https://e.com' in body
    assert len(body) > len(orch.build_report('2026-12-13 08:13:00', picks, holdings, None, {'일치': 20}))


def test_email_handles_missing_learning_and_empty_inputs():
    body = orch.build_email_html('t', [], [], [], {}, {'topic': None, 'links': [], 'error': '웹 검색 불가: X'})
    assert '웹 검색 불가: X' in body and '대상 없음' in body


def test_email_has_item_evidence_for_a_b_c_at_bottom():
    """사용자 요청(2026-12-13): 메일 마지막 근거에 A(7)·B(8)·C(8) 항목별 근거와 검증 계획·한계를 싣는다."""
    counts = [len(rows) for rows in orch.ITEM_EVIDENCE.values()]
    assert counts == [7, 8, 8]
    body = orch.build_email_html('t', [], [], [], {}, {'topic': None, 'links': [], 'error': 'x'})
    assert body.index('<h3>근거</h3>') < body.index('항목별 근거') < body.index('<h4>출처</h4>')
    for group in orch.ITEM_EVIDENCE:
        assert group in body
    assert '배점 근거 검증 계획' in body and 'https://nber.org/papers/w20592' in body
    assert '검증 전 — 과거 자료 수집 대기' in body and '미검증(이번 검증 대상 아님)' in body
    assert all(u.startswith('https://') for rows in orch.ITEM_EVIDENCE.values() for r in rows for _, u in r[4])


def test_every_item_has_basis_and_value_pool_note():
    """사용자 요청(2026-12-13): 근거에 비교 기준(KODEX200 상위30 중앙값 등)·계산 방법·한계를 모두 적는다."""
    names = [r[0] for rows in orch.ITEM_EVIDENCE.values() for r in rows]
    assert set(names) == set(orch.ITEM_BASIS)                           # 빠진 항목·남는 키 없음
    assert 'KODEX200' in orch.ITEM_BASIS['가치(PER·PBR 할인)'] and '업종 중앙값 아님' in orch.ITEM_BASIS['가치(PER·PBR 할인)']
    lgu = dict(stock='032640', per=12.8, evidence=[dict(항목='가치', 값=40.16)])
    assert '21.39배' in orch.value_pool_note([lgu])                    # 12.8 ÷ (1 − 0.4016)
    assert orch.value_pool_note([]).endswith('미확인')
    assert orch.value_pool_note([dict(stock='105560', per=8, evidence=[dict(항목='가치', 값=10)])]).endswith('미확인')
    body = orch.build_email_html('t', [lgu], [], [], {}, {'topic': None, 'links': [], 'error': 'x'})
    assert '비교 기준·계산 방법·한계' in body and '21.39배' in body and '6,085,279원' in body


def test_validation_status_and_latest_file(tmp_path):
    result = {'train': {'relative': {'mean': 0.03, 't': 4.1}},
              'weights': {'A': {'relative': {'status': '유의(배점)', 'weight': 40}}}}
    text = orch.validation_status('relative', 'A. 일반', dict(result, file='r.json'))
    assert 't 4.1' in text and '40점' in text
    assert orch.validation_status(None, 'C', result).startswith('미검증')
    assert orch.validation_status('relative', 'A', None).startswith('검증 전')
    assert orch.latest_validation(tmp_path / 'none') is None
    (tmp_path / 'result_20261213_000000.json').write_text('{"train": {}}', encoding='utf-8')
    (tmp_path / 'result_20261214_000000.json').write_text('{bad', encoding='utf-8')
    assert orch.latest_validation(tmp_path) is None                       # 가장 최근 파일이 깨졌으면 None
    (tmp_path / 'result_20261215_000000.json').write_text('{"train": {"a": 1}}', encoding='utf-8')
    assert orch.latest_validation(tmp_path)['file'] == 'result_20261215_000000.json'


def test_build_app_has_email_node(tmp_path):
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(tmp_path / 'c.sqlite', check_same_thread=False)) as conn:
        nodes = set(orch.build_app(conn).get_graph().nodes)
    assert 'build_email' in nodes
