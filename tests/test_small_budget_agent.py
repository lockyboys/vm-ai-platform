"""stock_agent/small_budget_agent.py · 오케스트레이터 B 섹션 테스트 (2026-12-13). 외부 호출 없음."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import small_budget_agent as sb  # noqa: E402
from stock_agent import stock_orchestrator_agent as orch  # noqa: E402


def _bars(n=70, start=8000.0, step=20.0, last_jump=0.0):
    out = []
    for i in range(n):
        c = start + step * i + (last_jump if i == n - 1 else 0)
        out.append(dict(date=f'2026-10-{i % 28 + 1:02d}', close=c, high=c * 1.02, low=c * 0.98, volume=300000))
    return out


def test_screen_filters_and_sorts():
    rows = [dict(ISU_CD='000010', ISU_NM='a', TDD_CLSPRC='8,000', MKTCAP='2e11', ACC_TRDVAL='3e9'),
            dict(ISU_CD='000020', ISU_NM='b', TDD_CLSPRC='9000', MKTCAP='2e11', ACC_TRDVAL='5e9'),
            dict(ISU_CD='000015', ISU_NM='우선주', TDD_CLSPRC='9000', MKTCAP='2e11', ACC_TRDVAL='9e9'),
            dict(ISU_CD='000030', ISU_NM='비쌈', TDD_CLSPRC='20000', MKTCAP='2e11', ACC_TRDVAL='9e9'),
            dict(ISU_CD='000040', ISU_NM='소형', TDD_CLSPRC='9000', MKTCAP='5e10', ACC_TRDVAL='9e9')]
    assert [c['code'] for c in sb.screen(rows)] == ['000020', '000010']
    assert sb.screen(None) == []


def test_status_flags_and_dilution():
    assert sb.status_flags(None) == ['관리·경고·정지 여부 미확인']
    ok = dict(mang_issu_cls_code='N', mrkt_warn_cls_code='00', temp_stop_yn='N')
    assert sb.status_flags(ok) == []
    assert sb.status_flags(dict(ok, mrkt_warn_cls_code='02', temp_stop_yn='Y')) == ['투자경고·위험', '거래정지']
    assert sb.dilution_count([dict(report_nm='주요사항보고서(유상증자결정)'), dict(report_nm='[기재정정]전환사채권발행결정'),
                              dict(report_nm='자기주식취득결정')]) == 2


def test_score_b_uptrend_and_hard_rules():
    bench = _bars(start=30000, step=10)
    cand = dict(code='000020', name='b', close=0, mktcap=2e11, flags=[], bars=_bars(),
                operating=(130.0, 100.0), revenue=(1000.0, 900.0), cashflow=200.0, per=10.0)
    s = sb.score_b(cand, bench, 20.0)
    assert s['items']['trend'] == 20 and s['items']['profit'] == 15 and s['items']['finance'] == 8   # 20% → 4구간
    assert s['total'] == sum(s['items'].values()) and s['plan']['target_qty'] >= 1
    assert s['plan']['first_qty'] >= 1 and s['plan']['stop'] < s['bars'][-1]['close']
    short = sb.score_b(dict(cand, bars=_bars(30)), bench, 20.0)
    assert short['total'] == 0 and any('일봉 부족' in h for h in short['hard'])
    jump = sb.score_b(dict(cand, bars=_bars(last_jump=4000)), bench, 20.0)
    assert '하루 30% 이상 급등 직후' in jump['hard']


def test_select_respects_pass_and_hard():
    a = dict(code='1', total=90, hard=[], metrics={'rr': 3})
    b = dict(code='2', total=80, hard=['관리종목'], metrics={'rr': 3})
    c = dict(code='3', total=70, hard=[], metrics={'rr': 3})
    passed, watch = sb.select([c, b, a])
    assert [p['code'] for p in passed] == ['1'] and [w['code'] for w in watch] == ['2', '3']


def test_orchestrator_b_section_and_median():
    lgu = dict(stock='032640', per=12.8, evidence=[dict(항목='가치', 값=40.16)])
    assert orch.value_pool_median([lgu]) == 21.39 and orch.value_pool_median([]) is None
    small = dict(status='완료', day='20261211', candidates=1, rules=dict(cap_per_stock=166666), watch=[],
                 picks=[dict(code='028670', name='팬오션', close=5510, total=80, hard=[], items={}, metrics={'rr': 2.5},
                             plan=dict(first_qty=3, first_amount=16530, target_qty=12, max_amount=66120, stop=5100, target=6200))])
    html = orch.small_section_html(small, [dict(code='028670')])
    assert 'B. 소액 선별' in html and '통과 건수: 1' in html and '보유 중복' in html and '1차 3주 16,530원' in html
    assert '선정 없음' in orch.small_section_html(dict(picks=[], watch=[]), [])
    body = orch.build_email_html('t', [], [], [], {}, {'topic': None, 'links': [], 'error': 'x'}, small=small)
    assert body.index('<h3>B. 소액 선별') < body.index('오늘의 주식 공부')
