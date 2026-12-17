"""korea_daily_report_agent.build_report 길이 회귀 테스트 (2026-12-13).

문제: 2026-12-11 보고서 본문이 18,417자라 텔레그램 5조각(message_id 38~42)으로 나뉘어 발송됐다.
기대: 20종목을 넣어도 본문은 메시지 1개(CHUNK_LIMIT 이하)이고, 후보·상위 5종목·KRX 대조 요약은 남는다.
외부 호출(DB·텔레그램) 없이 순수 함수만 검사한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import korea_daily_report_agent as agent  # noqa: E402


def _row(k: int) -> dict:
    """채점 결과 1건(실제 저장 형식과 같은 키). 근거 문구는 실제처럼 길게 만든다."""
    evidence = [dict(항목=f'항목{j}', 지표='매출 증가율(전년동기, %) ' * 3, 값=12.34,
                     구간=[0, 3, 6, 10, 20], 점수=0 if j == 0 else 5, 만점=15,
                     출처='DART fnlttSinglAcnt.json 매출액 당기/전기 누계 ' * 2)
                for j in range(7)]
    return dict(stock=f'{k:06d}', name=f'종목{k}', total=55 + k, price_bonus=k % 6,
                close=10000.0 + k, price_date='2026-12-10',
                krx_check=dict(date='2026-12-10', close=None, status='해당 거래일·종목 자료 없음'),
                evidence=evidence)


def test_report_fits_one_telegram_message():
    """문제 재현: 20종목이어도 본문은 1개 메시지에 들어가야 한다."""
    report = agent.build_report([_row(k) for k in range(20)], '2026-12-11 07:00:02')
    assert len(report) <= agent.CHUNK_LIMIT
    assert len(agent.split_message(report)) == 1


def test_report_keeps_candidates_top5_and_krx_summary():
    """55~74점 20종목 → 70점 이상 5종목이 후보로 남고, 상위 5종목·KRX 요약·기준일도 남는다."""
    report = agent.build_report([_row(k) for k in range(20)], '2026-12-11 07:00:02')
    assert '[70점 이상 — 점수 상위 후보]' in report
    assert '종목19(000019) 74점' in report
    assert '[상위 5종목 총점]' in report
    assert '[KRX 종가 대조] 해당 거래일·종목 자료 없음 20' in report
    assert 'KIS 일봉 기준일: 2026-12-10' in report


def test_report_empty_input_is_safe():
    """잘못된 입력(0건)도 예외 없이 '70점 이상 없음'과 '대상 없음'을 보여 준다."""
    report = agent.build_report([], '2026-12-11 07:00:02')
    assert '[70점 이상 없음]' in report
    assert '[KRX 종가 대조] 대상 없음' in report
