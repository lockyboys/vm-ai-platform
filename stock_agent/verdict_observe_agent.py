# =============================================================================
# File Name   : stock_agent/verdict_observe_agent.py
# Purpose     : 한국 채점 문서(stock_korea_daily_score)에 20·60거래일 사후 판정을
#               근거와 함께 기록하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-14
# Description : 채점 당시 70점 이상 후보군이 실제로 벤치마크(KODEX200)보다 나았는지를
#               20거래일·60거래일 두 시점에서 판정해 verdict_json 에 저장한다.
#               판정값만 남기지 않고 후보군 수익률·벤치마크 수익률·초과수익률·대상 종목을
#               함께 저장한다. 근거 없는 판정은 신뢰하지 않는다는 운영 원칙에 따른 것이다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261214 | Claude | 신규 작성(사용자 확정 규칙: KODEX200 / 20·60거래일 / ±3%p /
#                     pass_line 이상 후보군 평균). common/database.py 에 같은 날 추가한
#                     MariaMongoWriteService.update_mongodb_document 를 사용한다.
#                     시세·DB 접근은 기존 모듈을 재사용하고 로직을 복제하지 않는다.
# =============================================================================
"""채점 결과의 사후 판정 에이전트.

판정 규칙 (2026-12-14 사용자 확정)
    대상   : 그날 pass_line(현재 70) 이상을 받은 후보군의 단순 평균 수익률
    벤치마크: 같은 기간 069500(KODEX200) 수익률
    기간   : 20거래일, 60거래일 두 시점 모두
    판정   : 초과수익률 +3%p 이상 HELPED / -3%p 이하 HURT / 그 사이 NEUTRAL

    거래일은 별도 휴장일 달력 없이 069500 일봉이 존재하는 날로 센다.
    채점일 종가를 기준으로 하고, 그날 이후 N번째 거래일 종가와 비교한다.

LangGraph 구성 (이 파일의 build_app)
    find_targets ─┬─(대상 없음)        → report_empty → END
                  └─(대상 있음)        → fetch_prices → judge → save_verdict → verify → END
    체크포인트: logs/verdict_observe/checkpoints.sqlite

실행 모드 (실행기가 허용하는 argv 는 --preview 하나)
    --preview  : 아무것도 쓰지 않는다. 판정 대상과 계산 결과만 출력한다.
    (인자 없음): 실제 저장. 이미 해당 시점 판정이 있으면 건너뛴다(재실행 안전).

한계 (판정 결과를 읽을 때 반드시 함께 볼 것)
    - 표본 1건으로는 점수 체계의 타당성을 증명할 수 없다. 최소 30건 이상 누적이 필요하다.
    - 20거래일 수익률은 시장 전체 변동과 업종 쏠림에 크게 좌우된다.
    - 후보군 단순 평균이며 비중·거래비용·세금을 반영하지 않는다.
    - 상장폐지·거래정지 종목은 일봉이 끊겨 평균에서 제외되므로 생존 편향이 남는다.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 기존 모듈 재사용(로직 복제 금지).
# - 시세: harness/stock_analysis.py 의 KIS 클라이언트와 일봉 파서
# - 저장: stock_agent/korea_daily_report_agent.py 의 Repository·MongoDB 접근 helper
from harness.stock_analysis import KisMarketData, SETTINGS, parse_bars  # noqa: E402
from stock_agent import korea_daily_report_agent as rpt  # noqa: E402
from common.database import MariaMongoWriteService  # noqa: E402

STATE_DIR = ROOT / "logs" / "verdict_observe"   # 이 에이전트 전용 체크포인트 폴더

COLLECTION = rpt.COLLECTION                     # stock_korea_daily_score
OBJECT_CODE = rpt.OBJECT_CODE                   # MONGODB_STOCK_KOREA_DAILY_SCORE
PROGRAM_ID = "STOCK_VERDICT_OBSERVE"            # 적재·등록 PROGRAM_ID 와 다르다

BENCH = "069500"                                # KODEX200. 지수 API 는 허용 경로가 아니라 ETF 로 대신한다.
HORIZONS = (20, 60)                             # 판정 시점(거래일)
THRESHOLD_PP = 3.0                              # HELPED/HURT 경계(%p)
VERDICT_FIELD = "verdict_json"


class AgentState(TypedDict, total=False):
    """노드 사이에 넘기는 상태. preview 면 저장 노드가 쓰기를 하지 않는다."""
    preview: bool
    started_at: str
    targets: list[dict[str, Any]]      # 판정이 필요한 채점 문서들
    bars: dict[str, list[dict]]        # 종목코드 → 일봉
    verdicts: list[dict[str, Any]]     # 문서별 계산 결과
    saved: list[str]                   # 저장한 문서 _id
    report: dict[str, Any]


# ---------------------------------------------------------------------------
# 계산 — 외부 호출 없는 순수 함수(테스트 대상)
# ---------------------------------------------------------------------------

def trading_days_after(bench_bars: list[dict], base_day: str) -> list[str]:
    """벤치마크 일봉을 기준으로 base_day 다음 거래일들을 순서대로 돌려준다.

    휴장일 달력을 따로 두지 않기 위해 069500 일봉이 있는 날을 거래일로 본다.
    base_day 자체는 제외한다(채점일 종가가 기준점이므로).
    """
    days = [bar["date"] for bar in bench_bars if bar.get("date")]
    return [day for day in sorted(days) if day > base_day]


def close_on(bars: list[dict], day: str) -> float | None:
    """해당 날짜의 종가. 그 날 일봉이 없으면 None(미확인)."""
    for bar in bars:
        if bar.get("date") == day:
            value = bar.get("close")
            return None if value in (None, 0) else float(value)
    return None


def return_pct(bars: list[dict], base_day: str, target_day: str) -> float | None:
    """base_day 종가 대비 target_day 종가의 수익률(%). 어느 한쪽이 없으면 None."""
    base = close_on(bars, base_day)
    target = close_on(bars, target_day)
    if base is None or target is None:
        return None
    return (target / base - 1.0) * 100.0


def classify(excess_pp: float) -> str:
    """초과수익률(%p)을 확정 규칙에 따라 판정 코드로 바꾼다."""
    if excess_pp >= THRESHOLD_PP:
        return "HELPED"
    if excess_pp <= -THRESHOLD_PP:
        return "HURT"
    return "NEUTRAL"


def cohort_from_document(document: dict) -> list[str]:
    """채점 문서에서 pass_line 이상을 받은 종목코드를 뽑는다.

    results 항목의 total 과 문서의 pass_line 을 쓴다. 둘 중 하나라도 없으면 빈 목록이다.
    종목코드 키는 채점 에이전트가 stock 에 넣는다.
    """
    pass_line = document.get("pass_line")
    if pass_line is None:
        return []
    cohort: list[str] = []
    for row in document.get("results") or []:
        total = row.get("total")
        code = row.get("stock")
        if total is None or not code:
            continue
        if float(total) >= float(pass_line):
            cohort.append(str(code))
    return cohort


def judge_document(document: dict, bars: dict[str, list[dict]],
                   bench_bars: list[dict]) -> dict[str, Any]:
    """문서 1건에 대해 20·60거래일 판정과 근거를 만든다.

    후보군이 비었거나 해당 거래일이 아직 오지 않았으면 그 시점은 결과에 넣지 않는다.
    일봉이 없어 수익률을 못 구한 종목은 평균에서 빠지며 그 수를 missing 에 남긴다.
    """
    base_day = document.get("run_date") or document.get("_id")
    cohort = cohort_from_document(document)
    result: dict[str, Any] = {
        "rule": {
            "benchmark": BENCH,
            "threshold_pp": THRESHOLD_PP,
            "target": "pass_line 이상 후보군 단순 평균",
            "pass_line": document.get("pass_line"),
            "trading_day_source": f"{BENCH} 일봉 존재일",
            "decided_on": "2026-12-14",
        },
        "base_date": base_day,
        "cohort": cohort,
    }
    if not cohort:
        result["note"] = "pass_line 이상 종목이 없어 판정 대상이 아니다"
        return result

    future_days = trading_days_after(bench_bars, base_day)
    for horizon in HORIZONS:
        key = f"d{horizon}"
        if len(future_days) < horizon:
            continue                      # 아직 그 거래일이 오지 않았다
        target_day = future_days[horizon - 1]
        bench_return = return_pct(bench_bars, base_day, target_day)
        if bench_return is None:
            continue                      # 벤치마크를 못 구하면 판정하지 않는다
        returns = [return_pct(bars.get(code) or [], base_day, target_day) for code in cohort]
        measured = [value for value in returns if value is not None]
        if not measured:
            continue
        cohort_return = sum(measured) / len(measured)
        excess = cohort_return - bench_return
        result[key] = {
            # 판정을 계산한 시각(KST). 저장 모듈과 같은 helper 를 써 시간대 처리를 일치시킨다.
            "observed_dt": rpt.now_kst(),
            "target_date": target_day,
            "cohort_return_pct": round(cohort_return, 2),
            "benchmark_return_pct": round(bench_return, 2),
            "excess_pp": round(excess, 2),
            "verdict": classify(excess),
            "measured_count": len(measured),
            "missing_count": len(cohort) - len(measured),
        }
    return result


def needs_verdict(document: dict) -> bool:
    """아직 20·60 판정이 둘 다 채워지지 않은 문서인지."""
    stored = document.get(VERDICT_FIELD) or {}
    return not all(f"d{horizon}" in stored for horizon in HORIZONS)


# ---------------------------------------------------------------------------
# LangGraph 노드
# ---------------------------------------------------------------------------

def find_targets_node(state: AgentState) -> dict:
    """판정이 필요한 채점 문서를 MongoDB 에서 찾는다(읽기 전용)."""
    mongodb = rpt.open_mongodb()
    try:
        documents = mongodb.find(COLLECTION, {}, sort=[("_id", 1)])
    finally:
        mongodb.close()
    targets = [doc for doc in documents if needs_verdict(doc)]
    return {"targets": targets}


def route_after_find(state: AgentState) -> str:
    """분기 한 곳: 판정 대상이 없으면 'empty', 있으면 'judge'."""
    return "judge" if state.get("targets") else "empty"


def report_empty_node(state: AgentState) -> dict:
    """판정할 문서가 없다는 사실만 출력한다."""
    report = {"mode": "preview" if state.get("preview") else "apply",
              "collection": COLLECTION, "targets": 0,
              "message": "20·60거래일 판정이 필요한 채점 문서가 없습니다."}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return {"report": report}


def fetch_prices_node(state: AgentState) -> dict:
    """대상 문서들의 후보군과 벤치마크 일봉을 모은다.

    채점일부터 오늘까지를 덮도록 조회 구간을 잡는다. 60거래일은 달력으로 약 90일이므로
    여유를 두고 채점일 기준 180일 뒤까지 요청한다.
    """
    client = KisMarketData()
    route, tr_id = SETTINGS["kis_routes"]["KR"]
    symbols = {BENCH}
    earliest = None
    for document in state.get("targets") or []:
        base_day = document.get("run_date") or document.get("_id")
        if base_day and (earliest is None or base_day < earliest):
            earliest = base_day
        symbols.update(cohort_from_document(document))

    start = date.fromisoformat(earliest) if earliest else date.today() - timedelta(days=30)
    end = date.today()
    bars: dict[str, list[dict]] = {}
    for symbol in sorted(symbols):
        rows: list[dict] = []
        window_end = end
        # KIS 일봉은 한 번에 100건 안팎이므로 구간을 나눠 거슬러 올라간다.
        for _ in range(4):
            params = dict(FID_COND_MRKT_DIV_CODE="J", FID_INPUT_ISCD=symbol,
                          FID_INPUT_DATE_1=start.strftime("%Y%m%d"),
                          FID_INPUT_DATE_2=window_end.strftime("%Y%m%d"),
                          FID_PERIOD_DIV_CODE="D", FID_ORG_ADJ_PRC="0")
            page = [row for row in rpt_kis_get(client, route, params, tr_id).get("output2", [])
                    if row and row.get("stck_bsop_date")]
            if not page:
                break
            rows.extend(page)
            parsed = parse_bars(rows, "KR")
            if parsed and parsed[0]["date"] <= start.isoformat():
                break
            if not parsed:
                break
            window_end = date.fromisoformat(parsed[0]["date"]) - timedelta(days=1)
            if window_end <= start:
                break
        bars[symbol] = parse_bars(rows, "KR") if rows else []
    return {"bars": bars}


def rpt_kis_get(client, route, params, tr_id):
    """시세 조회 1회. 허용 경로 검사는 호출 대상 모듈의 규칙을 그대로 따른다."""
    from stock_agent.score_korea20_agent import kis_get
    return kis_get(client, route, params, tr_id)


def judge_node(state: AgentState) -> dict:
    """문서별로 판정과 근거를 계산한다(저장하지 않는다)."""
    bars = state.get("bars") or {}
    bench_bars = bars.get(BENCH) or []
    verdicts = []
    for document in state.get("targets") or []:
        computed = judge_document(document, bars, bench_bars)
        if any(f"d{horizon}" in computed for horizon in HORIZONS):
            existing = dict(document.get(VERDICT_FIELD) or {})
            merged = {**existing, **computed}
            for horizon in HORIZONS:
                key = f"d{horizon}"
                if key in existing:
                    merged[key] = existing[key]
            verdicts.append({"_id": document["_id"], "verdict_json": merged})
    report = {"mode": "preview" if state.get("preview") else "apply",
              "collection": COLLECTION, "targets": len(state.get("targets") or []),
              "judged": len(verdicts), "verdicts": verdicts}
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return {"verdicts": verdicts, "report": report}


def save_verdict_node(state: AgentState) -> dict:
    """계산된 판정을 MongoDB 문서에 기록한다. preview 면 아무것도 쓰지 않는다.

    실행이력(sp_execution_history)을 같은 writer 컨텍스트에서 남겨, MariaDB 가 실패하면
    MongoDB 수정분이 update_mongodb_document 의 보상 복원으로 되돌아가게 한다.
    sp_object_execution_link 는 최초 적재 때 이미 만들어져 있으므로 새로 만들지 않는다.
    """
    if state.get("preview"):
        return {"saved": []}
    verdicts = state.get("verdicts") or []
    if not verdicts:
        return {"saved": []}

    repository = rpt.CommonDatabase(database_role=rpt.REPOSITORY_ROLE, connect_mongodb=False)
    mongodb = rpt.open_mongodb()
    saved: list[str] = []
    try:
        rpt.assert_schema_documented(repository, repository.database_name, rpt.GUARDED_TABLES)
        objects = rpt.registered_objects(repository, (OBJECT_CODE, "EXECUTION_HISTORY"))
        collection_object = objects[OBJECT_CODE]
        for item in verdicts:
            attempt_id = rpt.next_execution_history_id(
                repository, objects["EXECUTION_HISTORY"], PROGRAM_ID)
            with MariaMongoWriteService(repository, mongodb) as writer:
                writer.execute_verified_mariadb(
                    """INSERT INTO sp_execution_history
                       (execution_history_id, trace_id, engine_code, object_code,
                        object_id, generated_identifier, repository_status_code,
                        mongodb_status_code, execution_status_code, history_status_code,
                        created_by, program_id, client_ip)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (attempt_id, attempt_id, "OBJECT_RUNTIME", OBJECT_CODE,
                     collection_object["object_id"], item["_id"], "READY", "READY",
                     "RUNNING", "READY", rpt.ACTOR, PROGRAM_ID, rpt.CLIENT_IP),
                    expected_affected_rows=1,
                )
                # 기존 문서에 판정과 수정 감사 필드를 덧붙인다(생성 감사 필드는 건드리지 않는다).
                writer.update_mongodb_document(
                    collection_name=COLLECTION,
                    filter_document={"_id": item["_id"]},
                    set_fields={
                        VERDICT_FIELD: item["verdict_json"],
                        "updated_dt": rpt.now_kst(),
                        "updated_by": rpt.ACTOR,
                    },
                    expected_matched_count=1,
                )
                writer.execute_verified_mariadb(
                    """UPDATE sp_execution_history
                          SET execution_status_code = %s, mongodb_status_code = %s,
                              history_status_code = %s
                        WHERE execution_history_id = %s""",
                    ("SUCCESS", "SUCCESS", "SUCCESS", attempt_id),
                    expected_affected_rows=1,
                )
            saved.append(item["_id"])
    finally:
        repository.close() if hasattr(repository, "close") else None
    return {"saved": saved}


def verify_node(state: AgentState) -> dict:
    """저장 후 MongoDB 를 다시 읽어 판정이 실제로 들어갔는지 대조한다."""
    saved = state.get("saved") or []
    if not saved:
        return {}
    mongodb = rpt.open_mongodb()
    checked = []
    try:
        for document_id in saved:
            document = mongodb.find_one(COLLECTION, {"_id": document_id}) or {}
            stored = document.get(VERDICT_FIELD) or {}
            checked.append({"_id": document_id,
                            "horizons": sorted(k for k in stored if k.startswith("d")),
                            "updated_by": document.get("updated_by")})
    finally:
        mongodb.close()
    print(json.dumps({"verified": checked}, ensure_ascii=False, indent=2, default=str))
    return {"report": {**(state.get("report") or {}), "verified": checked}}


# 조회 → (대상 없음 | 시세 → 판정 → 저장 → 검증) 으로 분기한다.
def build_app(conn):
    """판정 단계를 노드로 잇고 실행 상태를 SQLite 에 저장한다.

    분기 한 곳:
      find_targets 뒤 — 판정 대상이 없으면 출력만 하고 끝낸다.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node("find_targets", find_targets_node)
    workflow.add_node("report_empty", report_empty_node)
    workflow.add_node("fetch_prices", fetch_prices_node)
    workflow.add_node("judge", judge_node)
    workflow.add_node("save_verdict", save_verdict_node)
    workflow.add_node("verify", verify_node)
    workflow.set_entry_point("find_targets")
    workflow.add_conditional_edges("find_targets", route_after_find,
                                   {"empty": "report_empty", "judge": "fetch_prices"})
    workflow.add_edge("report_empty", END)
    workflow.add_edge("fetch_prices", "judge")
    workflow.add_edge("judge", "save_verdict")
    workflow.add_edge("save_verdict", "verify")
    workflow.add_edge("verify", END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main() -> None:
    """--preview 면 계산 결과만 출력하고, 인자가 없으면 판정을 저장한다."""
    preview = "--preview" in sys.argv[1:]
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    thread_id = f"preview-{uuid4()}" if preview else f"observe-{date.today().isoformat()}"
    config_dict = {"configurable": {"thread_id": thread_id}}
    with closing(sqlite3.connect(STATE_DIR / "checkpoints.sqlite", check_same_thread=False)) as conn:
        app = build_app(conn)
        inputs = {"started_at": datetime.now().isoformat(), "preview": preview}
        app.invoke(None if app.get_state(config_dict).next else inputs, config_dict)


if __name__ == "__main__":
    main()
