# crontab/test_global_stock_agent.py
# 외부 API 호출 없이 채점 경계값, 가격 표시, 키 탐색, 공통 보고기간의 근거 요건을 검증한다.
from global_stock_agent import accept, price_score, ranking_key, render


# 누락된 가격, 하드 제외 판정, 잘못된 항목별 배점이 후보를 통과하지 않는지 확인한다.
def test_missing_data_and_hard_exclusion():
    row = dict(scores=[12,16,17,13,10,7,8], hard_pass=True, period="2026-06-30",
               fx=1, evidence="공시", risk="신용비용")
    assert accept(row, 124100, row["period"])
    assert not accept(row, 0, row["period"])
    assert not accept(dict(row, hard_pass=False), 124100, row["period"])
    assert not accept(dict(row, scores=[90]), 124100, row["period"])


# 원화 가격 구간의 경계와 가격·수요 합산 시 동점 처리 결과를 검증한다.
def test_price_and_demand():
    assert [price_score(x) for x in [20000,20001,50001,100001,200001]] == [5,4,3,2,1]
    assert ranking_key(dict(price_score=5, scores=[11])) == ranking_key(dict(price_score=4, scores=[14]))


# 보고서에서 실제 1주 가격과 통화, 총점, 가격점수, 항목별 점수가 함께 표시되는지 확인한다.
def test_report_contains_price_and_score():
    row = dict(name="예시", symbol="TEST", market="한국", day="2026-12-04",
               quote_source="KIS 일봉", price=14740, currency="KRW", price_score=5,
               scores=[10,13,17,12,9,4,5], evidence="공시", risk="실적")
    message = render([row], [], "2026-06-30")
    assert all(x in message for x in ("14,740 KRW", "총 70", "가격 5/5", "10/13/17/12/9/4/5"))


# 임시 설정으로 키의 환경변수 우선순위와 빈 값 거부를 검증한다.
def test_protected_gemini_key():
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from unittest.mock import patch
    from global_stock_agent import gemini_key
    with TemporaryDirectory() as tmp, patch.dict("os.environ", {}, clear=True):
        path = Path(tmp) / "settings"
        path.write_text("GOOGLE_API_KEY=test-only\n", encoding="utf-8")
        assert gemini_key(path) == "test-only"
        with patch.dict("os.environ", {"GEMINI_API_KEY": "injected"}):
            assert gemini_key(path) == "injected"
        path.write_text("GEMINI_API_KEY=\n", encoding="utf-8")
        try:
            gemini_key(path)
        except RuntimeError as exc:
            assert "GEMINI_API_KEY" in str(exc)
        else:
            raise AssertionError("빈 키 허용")


# 공시 근거 부족 시 재검색 횟수와 미래 날짜·미확인 보고기간의 처리 결과를 검증한다.
def test_period_retries_without_inventing_date():
    from datetime import date
    from types import SimpleNamespace
    from unittest.mock import Mock
    from global_stock_agent import common_period
    chunk = SimpleNamespace(web=SimpleNamespace(uri="https://example.org/filing"))
    search = Mock(side_effect=[ValueError("검색 근거 없음"), (
        {"period": "2026-06-30", "evidence": "공통 반기 실적 발표 확인"}, [chunk])])
    assert common_period(search, date(2026, 12, 6)) == "2026-06-30"
    assert search.call_count == 2
    missing = Mock(side_effect=ValueError("검색 근거 없음"))
    assert common_period(missing, date(2026, 12, 6)) is None
    assert missing.call_count == 2
    future = Mock(return_value=({"period":"2027-06-30", "evidence":"발표"}, [chunk]))
    assert common_period(future, date(2026, 12, 6)) is None
