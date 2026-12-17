"""score_korea20_agent 의 KRX 대조 상태 문구 회귀 테스트 (2026-12-13).

배경
- 2026-12-11 07:13 예약 실행에서 krx_check 가 모두 '해당 거래일·종목 자료 없음'으로 나왔다.
- 2026-12-13 probe 로 확인한 결과 키·서비스 승인·ISU_CD(6자리 단축코드) 형식은 정상이었고,
  KRX 가 전 영업일 자료를 08:00 에 갱신하기 전이라 행이 0건이었던 것이 원인으로 보인다.
- 그래서 '행 0건(미발표)'과 '행은 있으나 종목 없음'을 구분하도록 krx_lookup_status 를 추가했다.

이 테스트는 외부 호출 없이 순수 함수만 검사한다.
"""
from __future__ import annotations

import sys
from pathlib import Path

# 프로젝트 루트를 import 경로에 올린다(다른 tests 와 같은 방식).
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import score_korea20_agent as agent  # noqa: E402


def test_empty_rows_reports_not_published():
    """행 0건(08:00 갱신 전 등)은 '미발표'로 보고해야 한다 — 문제 재현 케이스."""
    assert agent.krx_lookup_status([]).startswith('KRX 미발표')


def test_rows_present_keeps_original_message():
    """행이 있는데 대상 종목이 없으면 기존 문구를 유지한다."""
    rows = [{'BAS_DD': '20261210', 'ISU_CD': '095570', 'TDD_CLSPRC': '4060'}]
    assert agent.krx_lookup_status(rows) == '해당 거래일·종목 자료 없음'


def test_invalid_input_none_is_treated_as_empty():
    """잘못된 입력(None)도 예외 없이 '미발표'로 처리한다."""
    assert agent.krx_lookup_status(None).startswith('KRX 미발표')


def test_krx_closes_matches_short_code_and_date():
    """probe 로 확인한 실제 필드 형식(ISU_CD 6자리, BAS_DD yyyymmdd)으로 대조가 되는지 확인."""
    rows = [
        {'BAS_DD': '20261210', 'ISU_CD': '271560', 'TDD_CLSPRC': '119,900'},
        {'BAS_DD': '20261209', 'ISU_CD': '032640', 'TDD_CLSPRC': '15840'},  # 다른 날짜는 제외
        {'BAS_DD': '20261210', 'ISU_CD': '000000', 'TDD_CLSPRC': '0'},       # 0원은 제외
        'bad-row',                                                          # 잘못된 행은 무시
    ]
    closes = agent.krx_closes(rows, '20261210')
    assert list(closes) == ['271560']
    assert closes['271560'] == 119900
