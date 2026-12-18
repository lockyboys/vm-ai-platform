"""사후 판정 에이전트 계산부 테스트 (2026-12-14). 외부 호출(KIS·MongoDB·MariaDB) 없음.

확정 규칙(2026-12-14)
    대상    : pass_line 이상 후보군 단순 평균 수익률
    벤치마크: 069500(KODEX200) 같은 기간 수익률
    기간    : 20거래일, 60거래일
    판정    : 초과수익률 +3%p 이상 HELPED / -3%p 이하 HURT / 사이는 NEUTRAL

검증 범위
- 경계값 판정(+3.0, -3.0, 그 사이)
- 거래일 세기: 채점일 제외, 벤치마크 일봉 존재일 기준
- 후보군 추출: pass_line 미만 제외, 종목코드 없는 행 제외
- 기간 미도래 시 해당 시점 생략
- 일봉 결손 종목은 평균에서 제외하고 missing_count 에 반영
- 재실행 안전: 이미 두 시점 판정이 있으면 대상이 아니다
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stock_agent import verdict_observe_agent as obs  # noqa: E402


def bars_from(prices: dict[str, float]) -> list[dict]:
    """{'2026-12-07': 100.0, ...} 를 일봉 목록으로 바꾼다."""
    return [{"date": day, "close": price} for day, price in sorted(prices.items())]


def make_bench(days: int, start_price: float = 100.0, step: float = 0.0) -> list[dict]:
    """채점일 2026-12-07 부터 거래일을 days 개 만든다(주말 무시, 연속 일자)."""
    prices = {}
    for i in range(days + 1):
        day = f"2026-12-{7 + i:02d}" if 7 + i <= 31 else f"2027-01-{7 + i - 31:02d}"
        prices[day] = start_price + step * i
    return bars_from(prices)


# ---------------------------------------------------------------------------
# 판정 경계값
# ---------------------------------------------------------------------------

def test_classify_boundaries():
    """+3.0 과 -3.0 은 경계 포함이다. 그 사이는 잡음 구간으로 NEUTRAL."""
    assert obs.classify(3.0) == "HELPED"
    assert obs.classify(3.01) == "HELPED"
    assert obs.classify(2.99) == "NEUTRAL"
    assert obs.classify(0.0) == "NEUTRAL"
    assert obs.classify(-2.99) == "NEUTRAL"
    assert obs.classify(-3.0) == "HURT"
    assert obs.classify(-10.0) == "HURT"


# ---------------------------------------------------------------------------
# 거래일 세기
# ---------------------------------------------------------------------------

def test_trading_days_exclude_base_day():
    """채점일 자체는 거래일 계산에서 빠진다(그날 종가가 기준점이므로)."""
    bench = bars_from({"2026-12-07": 100, "2026-12-08": 101, "2026-12-09": 102})
    assert obs.trading_days_after(bench, "2026-12-07") == ["2026-12-08", "2026-12-09"]


def test_trading_days_skip_missing_sessions():
    """휴장일은 일봉이 없으므로 자연히 건너뛴다(별도 달력 불필요)."""
    bench = bars_from({"2026-12-07": 100, "2026-12-10": 101})   # 08·09 휴장 가정
    assert obs.trading_days_after(bench, "2026-12-07") == ["2026-12-10"]


# ---------------------------------------------------------------------------
# 수익률
# ---------------------------------------------------------------------------

def test_return_pct_and_missing_bar():
    """수익률은 부동소수 연산이라 근사 비교한다(연산 순서에 따라 끝자리가 달라진다)."""
    bars = bars_from({"2026-12-07": 100.0, "2026-12-08": 110.0})
    assert obs.return_pct(bars, "2026-12-07", "2026-12-08") == pytest.approx(10.0)
    assert obs.return_pct(bars, "2026-12-07", "2026-12-09") is None   # 대상일 일봉 없음
    assert obs.return_pct(bars, "2026-12-06", "2026-12-08") is None   # 기준일 일봉 없음


# ---------------------------------------------------------------------------
# 후보군 추출
# ---------------------------------------------------------------------------

def test_cohort_only_includes_pass_line_and_above():
    document = {"pass_line": 70, "results": [
        {"stock": "271560", "total": 72},
        {"stock": "032640", "total": 70},     # 경계 포함
        {"stock": "000660", "total": 66},     # 미달 제외
        {"stock": None, "total": 90},         # 종목코드 없음 제외
        {"stock": "005930"},                  # 점수 없음 제외
    ]}
    assert obs.cohort_from_document(document) == ["271560", "032640"]


def test_cohort_empty_without_pass_line():
    """pass_line 이 없으면 기준이 없으므로 후보군을 만들지 않는다."""
    assert obs.cohort_from_document({"results": [{"stock": "005930", "total": 99}]}) == []


# ---------------------------------------------------------------------------
# 문서 판정
# ---------------------------------------------------------------------------

def test_judge_skips_horizon_not_reached():
    """20거래일이 아직 안 지났으면 d20 자체를 만들지 않는다(빈 판정 금지)."""
    bench = make_bench(5)
    document = {"_id": "2026-12-07", "run_date": "2026-12-07", "pass_line": 70,
                "results": [{"stock": "271560", "total": 72}]}
    result = obs.judge_document(document, {"271560": bench}, bench)
    assert "d20" not in result and "d60" not in result
    assert result["cohort"] == ["271560"]


def test_judge_marks_helped_with_evidence():
    """후보군이 벤치마크를 3%p 넘게 앞서면 HELPED 이고 근거가 함께 남는다."""
    bench = make_bench(25, start_price=100.0, step=0.0)          # 벤치마크 0%
    cohort_bars = make_bench(25, start_price=100.0, step=1.0)    # 20거래일 뒤 +20%
    document = {"_id": "2026-12-07", "run_date": "2026-12-07", "pass_line": 70,
                "results": [{"stock": "271560", "total": 72}]}
    result = obs.judge_document(document, {"271560": cohort_bars}, bench)
    d20 = result["d20"]
    assert d20["verdict"] == "HELPED"
    assert d20["benchmark_return_pct"] == 0.0
    assert d20["cohort_return_pct"] == 20.0
    assert d20["excess_pp"] == 20.0
    assert d20["measured_count"] == 1 and d20["missing_count"] == 0
    assert result["rule"]["benchmark"] == "069500"
    assert result["rule"]["threshold_pp"] == 3.0


def test_judge_marks_hurt_when_cohort_lags():
    """후보군이 3%p 넘게 뒤지면 HURT."""
    bench = make_bench(25, start_price=100.0, step=1.0)          # 벤치마크 +20%
    cohort_bars = make_bench(25, start_price=100.0, step=0.0)    # 후보군 0%
    document = {"_id": "2026-12-07", "run_date": "2026-12-07", "pass_line": 70,
                "results": [{"stock": "271560", "total": 72}]}
    assert obs.judge_document(document, {"271560": cohort_bars}, bench)["d20"]["verdict"] == "HURT"


def test_judge_counts_missing_bars():
    """일봉이 없는 종목은 평균에서 빠지고 missing_count 로 드러난다(생존 편향 표시)."""
    bench = make_bench(25)
    cohort_bars = make_bench(25, start_price=100.0, step=1.0)
    document = {"_id": "2026-12-07", "run_date": "2026-12-07", "pass_line": 70,
                "results": [{"stock": "271560", "total": 72},
                            {"stock": "999999", "total": 71}]}   # 일봉 없음(상장폐지 가정)
    d20 = obs.judge_document(document, {"271560": cohort_bars}, bench)["d20"]
    assert d20["measured_count"] == 1
    assert d20["missing_count"] == 1


def test_judge_returns_note_when_cohort_empty():
    """70점 이상이 없던 날은 판정 대상이 아니라는 사실을 남긴다."""
    bench = make_bench(25)
    document = {"_id": "2026-12-07", "run_date": "2026-12-07", "pass_line": 70,
                "results": [{"stock": "000660", "total": 66}]}
    result = obs.judge_document(document, {}, bench)
    assert result["cohort"] == []
    assert "note" in result and "d20" not in result


# ---------------------------------------------------------------------------
# 재실행 안전
# ---------------------------------------------------------------------------

def test_needs_verdict():
    assert obs.needs_verdict({}) is True
    assert obs.needs_verdict({"verdict_json": {"d20": {}}}) is True       # 60 미완
    assert obs.needs_verdict({"verdict_json": {"d20": {}, "d60": {}}}) is False


def test_graph_nodes():
    """LangGraph 그래프가 기대한 6개 노드로 컴파일돼야 한다."""
    import sqlite3
    with sqlite3.connect(":memory:", check_same_thread=False) as c:
        app = obs.build_app(c)
        assert {"find_targets", "report_empty", "fetch_prices",
                "judge", "save_verdict", "verify"} <= set(app.get_graph().nodes)


def test_route_after_find():
    assert obs.route_after_find({"targets": [{"_id": "x"}]}) == "judge"
    assert obs.route_after_find({"targets": []}) == "empty"
    assert obs.route_after_find({}) == "empty"


def test_judge_node_preserves_existing_d20_when_adding_d60():
    # 목적: 이미 d20 판정이 저장된 문서에 d60이 추가될 때 기존 d20 판정과 메타데이터가 유실되지 않고 병합되는지 검증한다.
    bench = make_bench(65)
    doc = {
        "_id": "doc-2026-09-01",
        "run_date": bench[0]["date"],
        "pass_line": 70,
        "results": [{"stock": "005930", "total": 75}],
        "verdict_json": {
            "base_date": bench[0]["date"],
            "d20": {
                "observed_dt": "2026-10-01T09:00:00+09:00",
                "target_date": bench[20]["date"],
                "cohort_return_pct": 5.0,
                "benchmark_return_pct": 1.0,
                "excess_pp": 4.0,
                "verdict": "HELPED",
                "measured_count": 1,
                "missing_count": 0,
            }
        },
    }
    bars = {"069500": bench, "005930": bench}
    out = obs.judge_node({"targets": [doc], "bars": bars, "preview": True})
    assert out["report"]["judged"] == 1
    merged = out["verdicts"][0]["verdict_json"]
    assert "d20" in merged and "d60" in merged
    assert merged["d20"]["verdict"] == "HELPED"
    assert merged["d20"]["excess_pp"] == 4.0
    assert merged["d20"]["observed_dt"] == "2026-10-01T09:00:00+09:00"
    assert "verdict" in merged["d60"]
