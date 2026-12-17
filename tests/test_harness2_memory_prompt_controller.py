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
