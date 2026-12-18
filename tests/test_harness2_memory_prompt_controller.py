# 목적: harness2 EXPERIENCE 메모리 회상, 사후 검증(verdict_json: HELPED/HURT/NEUTRAL) 활용,
#       프롬프트 반영 및 LLM 제어 분기 그래프의 동작을 검증한다.
# 이유: verdict_observe_agent.py가 기록하는 verdict_json 결과가 메모리 우선순위·프롬프트 경고/강화·
#       단계 제어에 반영되는지 확인하기 위함이다.
# 주의점: 외부 DB·시세·LLM API 호출 없이 메모리·콜백 조합으로 단위 검증한다.
from __future__ import annotations

from typing import TypedDict

from stock_agent.harness2_memory_prompt_controller import (
    Harness2ExperienceMemory,
    Harness2MemoryStore,
    build_harness2_controlled_graph,
    build_report_with_verdict_feedback,
    compose_daily_report_from_store,
    decide_next_step_with_llm,
    evaluate_confidence_code,
    format_verdict_report_section,
    score_doc_to_experience,
    summarize_verdict_feedback,
)


class ControlledStockState(TypedDict, total=False):
    query: str
    market_cue: str
    current_stage: str
    active_prompt: str
    next_step: str
    step_count: int
    max_steps: int
    recalled_lessons: list[str]
    verdict_summaries: list[dict[str, object]]
    reverified_after_hurt: bool
    research_data: dict[str, object]
    analysis_result: dict[str, object]
    report_text: str


def test_harness2_memory_recall_and_llm_controlled_routing() -> None:
    store = Harness2MemoryStore(
        [
            Harness2ExperienceMemory(
                cue_text="환율 1450원 상향 돌파 + 거래대금 급감",
                lesson_text="수출주 가중치를 낮추고 현금 비중과 공시 근거를 먼저 확인한다.",
                confidence_code="HIGH",
                verdict_json={
                    "d20": {"verdict": "HELPED", "excess_pp": 4.5, "measured_count": 5},
                },
            )
        ]
    )

    decisions = iter(
        [
            {"next_step": "research", "updated_prompt": "PROMPT_V1_RESEARCH_FX"},
            {"next_step": "analysis", "updated_prompt": "PROMPT_V2_ANALYSIS_DEFENSIVE"},
            {"next_step": "report", "updated_prompt": "PROMPT_V3_REPORT_SUMMARY"},
            {"next_step": "end", "updated_prompt": "PROMPT_V4_DONE"},
        ]
    )

    def fake_llm_decider(_prompt: str, _state: dict[str, object]) -> dict[str, object]:
        return next(decisions)

    def research_node(state: ControlledStockState) -> dict[str, object]:
        return {"research_data": {"fx": 1465, "volume_drop": True}, "current_stage": "research"}

    def analysis_node(state: ControlledStockState) -> dict[str, object]:
        return {"analysis_result": {"stance": "defensive"}, "current_stage": "analysis"}

    def report_node(state: ControlledStockState) -> dict[str, object]:
        return {"report_text": "방어적 관점 요약 보고서", "current_stage": "report"}

    app = build_harness2_controlled_graph(
        state_schema=ControlledStockState,
        memory_store=store,
        base_prompt="기본 주식 분석 프롬프트",
        research_node=research_node,
        analysis_node=analysis_node,
        report_node=report_node,
        llm_decider=fake_llm_decider,
    )

    result = app.invoke(
        {
            "query": "환율 급등기 국내 대형주 점검",
            "market_cue": "환율 1450원 상향 돌파",
            "current_stage": "validate",
            "max_steps": 6,
        }
    )

    assert result["report_text"] == "방어적 관점 요약 보고서"
    assert result["next_step"] == "end"
    assert result["active_prompt"] == "PROMPT_V4_DONE"
    assert any("수출주 가중치" in lesson for lesson in result["recalled_lessons"])
    assert result["verdict_summaries"][0]["latest_verdict"] == "HELPED"


def test_verdict_json_helped_vs_hurt_affects_recall_and_prompt() -> None:
    hurt_mem = Harness2ExperienceMemory(
        cue_text="환율 급등 + 수출주 강세",
        lesson_text="수출주 비중을 공격적으로 확대한다.",
        confidence_code="MEDIUM",
        verdict_json={
            "d20": {"verdict": "HURT", "excess_pp": -4.2, "measured_count": 4},
        },
    )
    helped_mem = Harness2ExperienceMemory(
        cue_text="환율 급등 + 수출주 강세",
        lesson_text="공시·실적 확인 후 방어적 비중으로 접근한다.",
        confidence_code="HIGH",
        verdict_json={
            "d20": {"verdict": "HELPED", "excess_pp": 5.1, "measured_count": 4},
        },
    )

    store = Harness2MemoryStore([hurt_mem, helped_mem])
    recalled = store.recall("환율 급등 수출주", limit=2)

    assert recalled[0] == helped_mem
    assert summarize_verdict_feedback(hurt_mem.verdict_json)["latest_verdict"] == "HURT"
    assert "사후 검증 경고" in summarize_verdict_feedback(hurt_mem.verdict_json)["guidance_note"]


def test_from_documents_and_hurt_reverify_fallback() -> None:
    store = Harness2MemoryStore.from_documents(
        [
            {
                "cue_text": "코스닥 변동성 확대",
                "lesson_text": "고베타 종목 비중을 그대로 유지한다.",
                "confidence_code": "MEDIUM",
                "verdict_json": {"d60": {"verdict": "HURT", "excess_pp": -5.4, "measured_count": 6}},
            }
        ]
    )
    recalled = store.recall("코스닥 변동성", limit=1)
    assert len(recalled) == 1

    # 빈 dict를 반환하는 decider는 사후 검증(HURT) 기반 기본 폴백(research 재확인)으로 안전하게 넘어간다.
    decision = decide_next_step_with_llm(
        prompt="제어 프롬프트",
        state={"research_data": {"ok": True}, "reverified_after_hurt": False},
        llm_decider=lambda _p, _s: {},
        recalled_memories=recalled,
    )
    assert decision["next_step"] == "research"


def test_format_verdict_report_section() -> None:
    mem = Harness2ExperienceMemory(
        cue_text="환율 급등",
        lesson_text="현금 비중과 공시를 먼저 확인한다.",
        confidence_code="HIGH",
        verdict_json={"d20": {"verdict": "HELPED", "excess_pp": 3.4, "measured_count": 5}},
    )
    section = format_verdict_report_section([mem])
    assert "[사후 검증(verdict_json) 교훈 반영]" in section
    assert "[HELPED · +3.4%p]" in section
    assert "현금 비중과 공시를 먼저 확인한다." in section
    assert format_verdict_report_section([]) == ""


def test_build_report_with_verdict_feedback() -> None:
    mem = Harness2ExperienceMemory(
        cue_text="코스닥 변동성 확대",
        lesson_text="고베타 종목 비중을 보수적으로 관리한다.",
        confidence_code="MEDIUM",
        verdict_json={"d60": {"verdict": "HURT", "excess_pp": -5.4, "measured_count": 6}},
    )
    base = "한국 20종목 채점 | 2026-12-18 08:10:00 KST"
    merged = build_report_with_verdict_feedback(base, [mem])
    assert base in merged
    assert "[사후 검증(verdict_json) 교훈 반영]" in merged
    assert "[HURT · -5.4%p]" in merged

    # 길이 한도(chunk_limit)를 초과하면 기존 보고서 본문을 훼손하지 않고 안전하게 유지한다.
    guarded = build_report_with_verdict_feedback(base, [mem], chunk_limit=len(base))
    assert guarded == base


def test_compose_daily_report_from_store() -> None:
    store = Harness2MemoryStore(
        [
            Harness2ExperienceMemory(
                cue_text="환율 급등",
                lesson_text="공시·실적 확인 후 보수적 접근",
                confidence_code="HIGH",
                verdict_json={"d20": {"verdict": "HELPED", "excess_pp": 2.8, "measured_count": 3}},
            )
        ]
    )
    composed = compose_daily_report_from_store("한국 20종목 채점 요약", query="환율", store=store)
    assert "한국 20종목 채점 요약" in composed
    assert "[HELPED · +2.8%p]" in composed
    assert compose_daily_report_from_store("한국 20종목 채점 요약", store=None) == "한국 20종목 채점 요약"


def test_evaluate_confidence_code_thresholds() -> None:
    assert evaluate_confidence_code(measured_count=0) == "LOW"
    assert evaluate_confidence_code(measured_count=10, valid_ratio=0.9) == "MEDIUM"
    assert evaluate_confidence_code(measured_count=30, valid_ratio=1.0) == "HIGH"
    assert evaluate_confidence_code(measured_count=30, min_high_samples=30, valid_ratio=0.85) == "MEDIUM"
    assert evaluate_confidence_code(measured_count=3, min_high_samples=3, valid_ratio=1.0) == "HIGH"
    assert evaluate_confidence_code(measured_count=5, min_high_samples=3, valid_ratio=0.5) == "LOW"


def test_from_documents_applies_domain_confidence_thresholds() -> None:
    docs = [
        {
            "cue_text": "보험 약관 PDF 헤더 검증",
            "lesson_text": "%PDF 매직바이트와 바이트 크기를 전수 확인한다.",
            "confidence_code": "LOW",
            "measured_count": 3,
            "valid_ratio": 1.0,
        },
        {
            "cue_text": "주식 단기 시그널",
            "lesson_text": "표본 부족 시 보수적으로 해석한다.",
            "confidence_code": "HIGH",
            "measured_count": 5,
            "valid_ratio": 1.0,
        },
    ]
    stock_store = Harness2MemoryStore.from_documents(docs)
    assert stock_store.recall("보험 약관", limit=1)[0].confidence_code == "MEDIUM"
    assert stock_store.recall("주식 단기", limit=1)[0].confidence_code == "MEDIUM"

    insurer_store = Harness2MemoryStore.from_documents(docs, min_high_samples=3)
    assert insurer_store.recall("보험 약관", limit=1)[0].confidence_code == "HIGH"


def test_from_mongodb_loader_and_llm_fallback_behavior() -> None:
    # 목적: document_loader 주입 경로와 빈 LLM 응답 폴백/최대 스텝 수렴을 검증한다.
    captured: dict[str, object] = {}

    def fake_loader(collection_name: str, query: dict[str, object], limit: int) -> list[dict[str, object]]:
        captured["collection_name"] = collection_name
        captured["query"] = query
        captured["limit"] = limit
        return [
            {
                "cue_text": "환율 1450원 상향 돌파",
                "lesson_text": "현금 비중 보수적 유지",
                "confidence_code": "LOW",
                "measured_count": 30,
                "valid_ratio": 1.0,
            }
        ]

    store = Harness2MemoryStore.from_mongodb(
        collection_name="stock_korea_daily_score",
        query={"market": "KR"},
        limit=15,
        document_loader=fake_loader,
    )
    assert captured == {"collection_name": "stock_korea_daily_score", "query": {"market": "KR"}, "limit": 15}
    recalled = store.recall("환율 1450원 돌파", limit=1)
    assert len(recalled) == 1
    assert recalled[0].confidence_code == "HIGH"

    # 빈 dict 반환 시 max_steps 도달 전까지는 단계를 진행하고, 한도 도달 시 end로 수렴한다.
    step_one = decide_next_step_with_llm(
        prompt="기본 지시",
        state={"step_count": 0, "max_steps": 3},
        llm_decider=lambda _p, _s: {},
    )
    step_cap = decide_next_step_with_llm(
        prompt="기본 지시",
        state={"step_count": 2, "max_steps": 3},
        llm_decider=lambda _p, _s: {},
    )
    assert step_one["next_step"] in {"research", "analysis", "report", "end"}
    assert step_cap["next_step"] == "end"


def test_score_doc_to_experience_pending_and_verdict() -> None:
    # 실측 2026-12-07 구조(verdict_json 없음)
    pending_doc = {
        "_id": "2026-12-07",
        "pass_line": 70,
        "results": [
            {
                "stock": "271560",
                "name": "오리온",
                "total": 72,
                "evidence": [{"항목": "매수시점", "점수": 0}],
            },
            {
                "stock": "032640",
                "name": "LG유플러스",
                "total": 70,
                "evidence": [{"항목": "수요", "점수": 0}, {"항목": "매수시점", "점수": 0}],
            },
            {"stock": "005930", "name": "삼성전자", "total": 56, "evidence": []},
        ],
    }
    assert score_doc_to_experience(pending_doc) is None

    pending_mem = score_doc_to_experience(pending_doc, include_pending=True)
    assert pending_mem is not None
    assert "2026-12-07" in pending_mem.cue_text
    assert "오리온" in pending_mem.cue_text
    assert "LG유플러스" in pending_mem.cue_text
    assert "삼성전자" not in pending_mem.cue_text
    assert pending_mem.confidence_code == "LOW"
    assert "사후 판정 대기" in pending_mem.lesson_text

    verdict_doc = {
        **pending_doc,
        "verdict_json": {
            "d20": {
                "verdict": "HELPED",
                "excess_pp": 4.2,
                "cohort_return_pct": 6.5,
                "measured_count": 3,
                "missing_count": 0,
            }
        },
    }
    store = Harness2MemoryStore.from_score_documents([pending_doc, verdict_doc], min_high_samples=3)
    recalled = store.recall("오리온 매수시점", limit=2)
    assert len(recalled) == 1
    assert recalled[0].confidence_code == "HIGH"
    assert "d20 HELPED" in recalled[0].lesson_text
    assert "+4.2" in recalled[0].lesson_text or "4.2%p" in recalled[0].lesson_text


def test_append_verdict_memory_section_integration(monkeypatch) -> None:
    # 목적: korea_daily_report_agent.append_verdict_memory_section이 verdict 문서를 변환·결합하고
    #       DB 예외 발생 시에도 기존 보고서 본문을 안전하게 반환하는지 검증한다.
    from stock_agent import korea_daily_report_agent as rpt

    class FakeMongo:
        def find(self, _col, _q, sort=None, limit=100):
            return [
                {
                    "run_date": "2026-10-01",
                    "pass_line": 70,
                    "results": [{"name": "삼성전자", "total": 78, "evidence": []}],
                    "verdict_json": {
                        "d20": {"verdict": "HELPED", "excess_pp": 4.2, "measured_count": 5, "missing_count": 0}
                    },
                }
            ]

        def close(self):
            return None

    monkeypatch.setattr(rpt, "open_mongodb", lambda: FakeMongo())
    merged = rpt.append_verdict_memory_section(
        "한국 20종목 요약",
        [{"name": "삼성전자", "total": 80}],
    )
    assert "한국 20종목 요약" in merged
    assert "[사후 검증(verdict_json) 교훈 반영]" in merged
    assert "HELPED" in merged

    monkeypatch.setattr(rpt, "open_mongodb", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
    fallback = rpt.append_verdict_memory_section("한국 20종목 요약", [{"name": "삼성전자", "total": 80}])
    assert fallback == "한국 20종목 요약"
