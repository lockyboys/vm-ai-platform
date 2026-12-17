"""가치 비교 모집단 KRX 시총 상위 200 교체 테스트 (2026-12-13). 외부 호출 없음(가짜 KRX 응답·가짜 KIS 조회)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stock_agent import score_korea20_agent as agent  # noqa: E402
from stock_agent import stock_orchestrator_agent as orch  # noqa: E402


def _row(code, name, cap, day='20261211'):
    return dict(BAS_DD=day, ISU_CD=code, ISU_NM=name, MKTCAP=str(cap))


def test_top_by_mktcap_filters_and_sorts():
    rows = [_row('005930', '삼성전자', 1000), _row('005935', '삼성전자우', 900),      # 우선주 제외
            _row('000660', 'SK하이닉스', 800), _row('123450', '하나스팩1호', 700),    # 스팩 제외
            _row('330590', '롯데리츠', 600), _row('035420', 'NAVER', 500),            # 리츠 제외
            _row('011111', '다른날', 9999, day='20261210'),                             # 다른 거래일 제외
            _row('022220', '시총없음', '-'), 'not-a-dict', _row('12345', '짧은코드', 400)]
    top = agent.krx_top_by_mktcap(rows, '20261211', size=2)
    assert [c for c, _, _ in top] == ['005930', '000660']
    assert agent.krx_top_by_mktcap(rows, '20261211')[-1][0] == '035420'


def test_top_by_mktcap_bad_input():
    assert agent.krx_top_by_mktcap(None, '20261211') == []
    assert agent.krx_top_by_mktcap([], '20261211') == []


def test_build_pool_krx200_fails_on_short_or_failed_reply(monkeypatch):
    monkeypatch.setattr(agent.krx_openapi_probe, 'call', lambda *a: dict(ok=False, status=401))
    with pytest.raises(ValueError):
        agent.build_value_pool_krx200(object(), 'k', '20261211')
    monkeypatch.setattr(agent.krx_openapi_probe, 'call',
                        lambda *a: dict(ok=True, data=dict(OutBlock_1=[_row('005930', 'A', 1)])))
    with pytest.raises(ValueError):                              # 150개 미만이면 모집단으로 쓰지 않는다
        agent.build_value_pool_krx200(object(), 'k', '20261211')


def test_build_pool_krx200_medians(monkeypatch):
    rows = [_row(f'{i:05d}0', f'종목{i}', 1000 - i) for i in range(1, 201)]
    monkeypatch.setattr(agent.krx_openapi_probe, 'call', lambda *a: dict(ok=True, data=dict(OutBlock_1=rows)))
    monkeypatch.setattr(agent.time, 'sleep', lambda s: None)
    monkeypatch.setattr(agent, 'fetch_price_info', lambda c, code: dict(per=float(int(code[:5]) % 20) or None, pbr=1.0))
    pool = agent.build_value_pool_krx200(object(), 'k', '20261211')
    assert pool['label'] == agent.KRX_POOL_LABEL and len(pool['members']) == 200
    assert pool['pbr_median'] == 1.0 and pool['per_samples'] < 200            # PER 0(None) 은 중앙값에서 뺀다


def test_pool_label_and_note():
    src = 'KIS inquire-price PER/PBR + KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사) 중앙값(업종 중앙값 아님)'
    assert orch.pool_label(src) == 'KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사)'
    assert orch.pool_label(None) == '가치 비교 모집단'
    note = orch.value_pool_note([dict(stock='032640', per=12.8, evidence=[dict(항목='가치', 값=40.16, 출처=src)])])
    assert '시가총액 상위 200종목' in note and '21.39배' in note
