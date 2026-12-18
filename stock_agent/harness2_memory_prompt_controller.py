# =============================================================================
# File Name   : stock_agent/harness2_memory_prompt_controller.py
# Purpose     : harness2 EXPERIENCE(cue/lesson/confidence/verdict) 구조로 메모리를 적재·조회하고,
#               20·60거래일 사후 검증(verdict_json: HELPED/HURT/NEUTRAL) 결과를 반영해
#               프롬프트 지침과 LLM 판단(또는 설정된 LLM 호출기)으로 그래프 분기·프롬프트 제어를
#               수행하는 모듈
# Author      : PARK HEAKYU
# Created     : 2026-12-18
# Description : 기존 stock_agent/korea_daily_report_agent.py, register_korea_score_object_agent.py,
#               verdict_observe_agent.py 를 훼손하지 않으면서, 사후 판정(verdict_json) 결과를
#               실제 메모리 가중·교훈 보정·프롬프트 제어에 활용하고 MongoDB 적재·LLM 결정을 지원한다.
# =============================================================================
"""harness2 기반 메모리 + 사후 검증(verdict_json) 연동 + 프롬프트 제어 에이전트 모듈.

핵심 기능:
    1) 사후 검증(verdict_json) 활용: verdict_observe_agent.py 가 기록하는
       d20 / d60 의 verdict('HELPED', 'HURT', 'NEUTRAL'), excess_pp, measured_count 등을
       읽어 메모리 신뢰도·우선순위와 프롬프트 경고/강화 지침에 반영한다.
    2) 메모리 저장·조회 및 MongoDB 연동: cue_text, lesson_text, confidence_code, verdict_json 형태의
       경험(EXPERIENCE) 메모리를 관리하고, 문맥 매칭·사후 판정 가중치를 합산해 회상하며
       stock_korea_daily_score 컬렉션(또는 주입된 reader)에서 메모리를 불러온다.
    3) 프롬프트 제어 및 LLM 결정: 사후 판정이 반영된 교훈과 현재 상태를 프롬프트에 조합하고,
       주입된 llm_decider 또는 기본 LLM 호출기(Gemini 등)·규칙 폴백으로
       다음 노드('research' | 'analysis' | 'report' | 'end')와 수정된 프롬프트를 결정한다.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

NextStep = Literal["research", "analysis", "report", "end"]
ALLOWED_NEXT_STEPS: tuple[NextStep, ...] = ("research", "analysis", "report", "end")


@dataclass(frozen=True)
class Harness2ExperienceMemory:
    """harness2 EXPERIENCE 양식 기반 메모리 레코드.

    입력/필드:
        cue_text: 다음에 언제 꺼내 쓸지 나타내는 장세·상황 단서(예: '환율 1450원 돌파 + 거래대금 급감').
        lesson_text: 그 상황에서 취할 행동·판단 규칙(예: '수출주 가중 하향, 재검색 후 보수적 분석').
        confidence_code: 신뢰도 등급('HIGH', 'MEDIUM', 'LOW').
        verdict_json: verdict_observe_agent.py 가 기록한 사후 판정 결과
                      (예: {'d20': {'verdict': 'HELPED', 'excess_pp': 5.2, 'measured_count': 6},
                           'd60': {'verdict': 'HURT', 'excess_pp': -4.1, 'measured_count': 6}}).
    """

    cue_text: str
    lesson_text: str
    confidence_code: str = "MEDIUM"
    verdict_json: dict[str, Any] = field(default_factory=dict)


def summarize_verdict_feedback(verdict_json: dict[str, Any] | None) -> dict[str, Any]:
    """verdict_json 의 d20/d60 사후 검증 결과를 요약해 메모리 가중치와 프롬프트 지침에 쓴다."""
    payload = verdict_json or {}
    d20 = payload.get("d20") if isinstance(payload.get("d20"), dict) else None
    d60 = payload.get("d60") if isinstance(payload.get("d60"), dict) else None

    d20_verdict = str(d20.get("verdict")).upper() if d20 and d20.get("verdict") else None
    d60_verdict = str(d60.get("verdict")).upper() if d60 and d60.get("verdict") else None

    latest_block = d60 or d20
    latest_verdict = (
        str(latest_block.get("verdict")).upper()
        if latest_block and latest_block.get("verdict")
        else "PENDING"
    )
    raw_excess = latest_block.get("excess_pp") if latest_block else None
    latest_excess_pp = float(raw_excess) if isinstance(raw_excess, (int, float)) else None

    measured_values = [
        int(blk["measured_count"])
        for blk in (d20, d60)
        if blk and isinstance(blk.get("measured_count"), (int, float))
    ]
    measured_count = max(measured_values) if measured_values else 0

    weight_delta = 0
    for v in (d20_verdict, d60_verdict):
        if v == "HELPED":
            weight_delta += 2
        elif v == "HURT":
            weight_delta -= 2

    if latest_verdict == "HELPED":
        guidance_note = (
            f"사후 검증 확인(d60={d60_verdict or '-'}, d20={d20_verdict or '-'}, "
            f"초과수익률={latest_excess_pp if latest_excess_pp is not None else '-'}%p, 표본={measured_count}종목): "
            f"과거 유효했던 교훈이므로 해당 판단 기준을 적극 반영하라."
        )
    elif latest_verdict == "HURT":
        guidance_note = (
            f"사후 검증 경고(d60={d60_verdict or '-'}, d20={d20_verdict or '-'}, "
            f"초과수익률={latest_excess_pp if latest_excess_pp is not None else '-'}%p, 표본={measured_count}종목): "
            f"과거 벤치마크 대비 부진했던 교훈이므로 그대로 따르지 말고 재조사·보수적 재검증을 우선하라."
        )
    elif latest_verdict == "NEUTRAL":
        guidance_note = (
            f"사후 검증 중립(d60={d60_verdict or '-'}, d20={d20_verdict or '-'}, "
            f"초과수익률={latest_excess_pp if latest_excess_pp is not None else '-'}%p): "
            f"±3%p 잡음 구간이므로 단독 확신 대신 추가 근거와 함께 참고하라."
        )
    else:
        guidance_note = "사후 검증 미도래(20·60거래일 판정 대기 중): 잠정 교훈으로만 참고하라."

    return {
        "latest_verdict": latest_verdict,
        "d20_verdict": d20_verdict,
        "d60_verdict": d60_verdict,
        "latest_excess_pp": latest_excess_pp,
        "measured_count": measured_count,
        "weight_delta": weight_delta,
        "guidance_note": guidance_note,
    }


def evaluate_confidence_code(
    *,
    measured_count: int,
    valid_ratio: float | None = None,
    min_high_samples: int = 30,
    min_medium_samples: int = 1,
    min_high_ratio: float = 0.99,
    min_medium_ratio: float = 0.80,
    fallback: str = "LOW",
) -> str:
    """적재 시점 표본 수와 통과율로 harness2 confidence_code를 판정한다.

    기본값(min_high_samples=30)은 stock_korea_daily_score의 사후 검증 기준을 따른다.
    보험 약관 크롤러 등 다른 도메인은 호출 시 min_high_samples 등을 오버라이드할 수 있다.
    """
    if measured_count <= 0:
        return fallback
    ratio = 1.0 if valid_ratio is None else float(valid_ratio)
    if measured_count >= min_high_samples and ratio >= min_high_ratio:
        return "HIGH"
    if measured_count >= min_medium_samples and ratio >= min_medium_ratio:
        return "MEDIUM"
    return "LOW"


def score_doc_to_experience(
    doc: dict[str, Any],
    *,
    min_high_samples: int = 30,
    include_pending: bool = False,
) -> Harness2ExperienceMemory | None:
    """stock_korea_daily_score 원본 문서를 Harness2ExperienceMemory로 변환한다.

    Args:
        doc: MongoDB stock_korea_daily_score 원본 문서(results/pass_line/verdict_json 등).
        min_high_samples: HIGH confidence 승격 최소 표본 수.
        include_pending: True면 verdict_json이 아직 없는 문서도 LOW로 적재한다.
    """
    if not isinstance(doc, dict):
        return None

    verdict_json = doc.get("verdict_json") if isinstance(doc.get("verdict_json"), dict) else {}
    has_verdict = any(k in verdict_json for k in ("d20", "d60"))
    if not has_verdict and not include_pending:
        return None

    run_date = str(doc.get("run_date") or doc.get("_id") or "unknown")
    pass_line = doc.get("pass_line", 70)
    results = doc.get("results") or []

    candidates = [
        row
        for row in results
        if isinstance(row, dict) and row.get("total") is not None and float(row["total"]) >= float(pass_line)
    ]
    cand_names = [str(row.get("name") or row.get("stock")) for row in candidates]
    zero_items: set[str] = set()
    for row in candidates:
        for ev in row.get("evidence") or []:
            if isinstance(ev, dict) and ev.get("점수") == 0 and ev.get("항목"):
                zero_items.add(str(ev["항목"]))

    cue_parts = [
        run_date,
        f"pass_line={pass_line}",
        f"후보={len(candidates)}종목({', '.join(cand_names) if cand_names else '없음'})",
    ]
    if zero_items:
        cue_parts.append(f"0점항목={','.join(sorted(zero_items))}")
    cue_text = " | ".join(cue_parts)

    if has_verdict:
        info = summarize_verdict_feedback(verdict_json)
        latest_key = "d60" if "d60" in verdict_json else "d20"
        latest = verdict_json.get(latest_key) or {}
        measured = int(latest.get("measured_count") or 0)
        missing = int(latest.get("missing_count") or 0)
        total = measured + missing
        valid_ratio = (measured / total) if total > 0 else 0.0
        excess_pp = latest.get("excess_pp")
        cohort_ret = latest.get("cohort_return_pct")
        lesson_text = (
            f"{latest_key} {info['latest_verdict']} "
            f"(초과수익률 {excess_pp}%p, 후보군 {cohort_ret}%, 표본 {measured}/{total})"
        )
        confidence_code = evaluate_confidence_code(
            measured_count=measured,
            valid_ratio=valid_ratio,
            min_high_samples=min_high_samples,
        )
    else:
        lesson_text = "사후 판정 대기(20·60거래일 미경과)"
        confidence_code = "LOW"

    return Harness2ExperienceMemory(
        cue_text=cue_text,
        lesson_text=lesson_text,
        confidence_code=confidence_code,
        verdict_json=verdict_json,
    )


class Harness2MemoryStore:
    """인메모리 + 키워드 매칭 + 사후 검증(verdict_json) 가중치 기반 경험 메모리 저장소.

    주의점:
        - 외부 DB 연결 없이도 단독 테스트·초기 검증이 가능하도록 설계했다.
        - 운영 저장소(stock_korea_daily_score의 cue_text/lesson_text/confidence_code/verdict_json)와
          동일한 키 이름을 사용해 추후 영속화 연동 시 필드 누락을 막는다.
    """

    def __init__(self, initial_memories: list[Harness2ExperienceMemory] | None = None) -> None:
        self._memories: list[Harness2ExperienceMemory] = list(initial_memories or [])

    def add_memory(self, memory: Harness2ExperienceMemory) -> None:
        """새 경험 메모리를 저장소에 추가한다.

        예외:
            ValueError: cue_text 또는 lesson_text가 비어 있는 경우 발생.
        """
        if not memory.cue_text.strip() or not memory.lesson_text.strip():
            raise ValueError("cue_text and lesson_text must not be empty.")
        self._memories.append(memory)

    def recall(self, context_text: str, limit: int = 3) -> list[Harness2ExperienceMemory]:
        """cue 교집합 점수와 사후 검증(verdict_json) 가중치를 합산해 관련 메모리를 회상한다."""
        if not self._memories or limit <= 0:
            return []
        tokens = {tok.strip().lower() for tok in context_text.replace("+", " ").split() if tok.strip()}
        scored: list[tuple[int, Harness2ExperienceMemory]] = []
        for item in self._memories:
            cue_tokens = {tok.strip().lower() for tok in item.cue_text.replace("+", " ").split() if tok.strip()}
            overlap = len(tokens & cue_tokens)
            verdict_info = summarize_verdict_feedback(item.verdict_json)
            total_score = (overlap * 10) + (int(verdict_info["weight_delta"]) if overlap > 0 else 0)
            scored.append((total_score, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        matched = [item for score, item in scored if score > 0]
        return (matched or [item for _, item in scored])[:limit]

    @classmethod
    def from_documents(
        cls,
        documents: list[dict[str, Any]],
        *,
        apply_confidence_thresholds: bool = True,
        min_high_samples: int = 30,
        min_medium_samples: int = 1,
        min_high_ratio: float = 0.99,
        min_medium_ratio: float = 0.80,
    ) -> "Harness2MemoryStore":
        """stock_korea_daily_score 형태 문서 목록에서 경험 메모리를 적재한다."""
        memories: list[Harness2ExperienceMemory] = []
        for doc in documents or []:
            if not isinstance(doc, dict):
                continue
            cue_text = str(doc.get("cue_text") or "").strip()
            lesson_text = str(doc.get("lesson_text") or "").strip()
            if not cue_text or not lesson_text:
                continue
            verdict_json = doc.get("verdict_json") if isinstance(doc.get("verdict_json"), dict) else {}
            raw_confidence = str(doc.get("confidence_code") or "MEDIUM").strip().upper() or "MEDIUM"
            if apply_confidence_thresholds:
                verdict_info = summarize_verdict_feedback(verdict_json)
                raw_measured = doc.get("measured_count")
                measured_count = (
                    int(raw_measured)
                    if isinstance(raw_measured, (int, float))
                    else int(verdict_info["measured_count"])
                )
                raw_ratio = doc.get("valid_ratio")
                valid_ratio = float(raw_ratio) if isinstance(raw_ratio, (int, float)) else None
                confidence_code = evaluate_confidence_code(
                    measured_count=measured_count,
                    valid_ratio=valid_ratio,
                    min_high_samples=min_high_samples,
                    min_medium_samples=min_medium_samples,
                    min_high_ratio=min_high_ratio,
                    min_medium_ratio=min_medium_ratio,
                    fallback=raw_confidence,
                )
            else:
                confidence_code = raw_confidence
            memories.append(
                Harness2ExperienceMemory(
                    cue_text=cue_text,
                    lesson_text=lesson_text,
                    confidence_code=confidence_code,
                    verdict_json=verdict_json,
                )
            )
        return cls(memories)

    @classmethod
    def from_score_documents(
        cls,
        documents: list[dict[str, Any]],
        *,
        min_high_samples: int = 30,
        include_pending: bool = False,
    ) -> "Harness2MemoryStore":
        """stock_korea_daily_score 원본 문서 목록을 어댑터로 변환해 경험 메모리를 적재한다."""
        memories: list[Harness2ExperienceMemory] = []
        for doc in documents or []:
            mem = score_doc_to_experience(
                doc,
                min_high_samples=min_high_samples,
                include_pending=include_pending,
            )
            if mem is not None:
                memories.append(mem)
        return cls(memories)

    @classmethod
    def from_mongodb(
        cls,
        *,
        collection_name: str = "stock_korea_daily_score",
        query: dict[str, Any] | None = None,
        limit: int = 100,
        document_loader: Callable[[str, dict[str, Any], int], list[dict[str, Any]]] | None = None,
    ) -> "Harness2MemoryStore":
        """MongoDB(또는 주입된 document_loader)에서 cue_text/lesson_text/confidence_code/verdict_json을 읽어 적재한다."""
        filter_query = dict(query or {})
        if document_loader is not None:
            docs = document_loader(collection_name, filter_query, limit)
            return cls.from_documents(docs)

        from stock_agent import korea_daily_report_agent as rpt

        mongodb = rpt.open_mongodb()
        docs = mongodb.find(collection_name, filter_query, sort=[("_id", -1)], limit=limit)
        return cls.from_documents(list(docs or []))


def _parse_json_decision(raw_text: str) -> dict[str, Any]:
    """LLM 응답 텍스트에서 JSON 객체({'next_step', 'updated_prompt'})를 안전하게 추출한다."""
    cleaned = (raw_text or "").strip()
    if cleaned.startswith("```"):
        lines = [line for line in cleaned.splitlines() if not line.strip().startswith("```")]
        cleaned = "\n".join(lines).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass
    return {}


def _call_ollama_decider(system_instruction: str, prompt: str, timeout: int = 15) -> dict[str, Any]:
    base_url = (os.getenv("OLLAMA_HOST") or os.getenv("OLLAMA_BASE_URL") or os.getenv("HARNESS2_OLLAMA_URL") or "").strip().rstrip("/")
    model = (os.getenv("HARNESS2_OLLAMA_MODEL") or os.getenv("OLLAMA_MODEL") or "qwen4b-fast:latest").strip()
    if not base_url or not model:
        return {}
    import urllib.request
    payload = {"model": model, "stream": False, "format": "json", "options": {"temperature": 0.1},
               "messages": [{"role": "system", "content": system_instruction}, {"role": "user", "content": prompt}]}
    req = urllib.request.Request(f"{base_url}/api/chat", data=json.dumps(payload).encode("utf-8"),
                                   headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return _parse_json_decision(str(((body.get("message") or {}).get("content")) or ""))
    except Exception:
        return {}

def _call_openai_decider(system_instruction: str, prompt: str, timeout: int = 15) -> dict[str, Any]:
    api_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not api_key:
        return {}
    import urllib.request
    model = (os.getenv("HARNESS2_OPENAI_MODEL") or "gpt-4o-mini").strip()
    payload = {"model": model, "temperature": 0.1, "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": system_instruction}, {"role": "user", "content": prompt}]}
    req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                   headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        return _parse_json_decision(str((((choices[0] or {}).get("message") or {}).get("content")) or ""))
    except Exception:
        return {}

def _call_claude_decider(system_instruction: str, prompt: str, timeout: int = 15) -> dict[str, Any]:
    api_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    if not api_key:
        return {}
    import urllib.request
    model = (os.getenv("HARNESS2_CLAUDE_MODEL") or "claude-sonnet-4-5").strip()
    payload = {"model": model, "max_tokens": 512, "temperature": 0.1, "system": system_instruction,
               "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=json.dumps(payload).encode("utf-8"),
                                   headers={"Content-Type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"},
                                   method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        blocks = body.get("content") or []
        return _parse_json_decision("".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict)))
    except Exception:
        return {}

def _call_gemini_decider(system_instruction: str, prompt: str, timeout: int = 15) -> dict[str, Any]:
    gemini_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not gemini_key:
        return {}
    import urllib.request
    model = (os.getenv("HARNESS2_DECIDER_MODEL") or "gemini-2.5-flash").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
    payload = {"contents": [{"role": "user", "parts": [{"text": f"{system_instruction}\n\n{prompt}"}]}],
               "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                   headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        candidates = body.get("candidates") or []
        parts = (((candidates[0] or {}).get("content") or {}).get("parts") or [])
        return _parse_json_decision("".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)))
    except Exception:
        return {}

def default_llm_step_decider(prompt: str, state: dict[str, Any]) -> dict[str, Any]:
    """Ollama -> OpenAI -> Claude -> Gemini 순으로 단계·프롬프트를 결정한다."""
    system_instruction = (
        "당신은 한국 주식 리포트 LangGraph 제어기입니다. "
        '반드시 JSON만 반환하세요: {"next_step": "research|analysis|report|end", "updated_prompt": "..."}.'
    )
    for caller in (_call_ollama_decider, _call_openai_decider, _call_claude_decider, _call_gemini_decider):
        decision = caller(system_instruction, prompt)
        if isinstance(decision, dict) and decision:
            return decision
    return {}

def _threshold_failure_directive(memories: list[Harness2ExperienceMemory]) -> str:
    low_items = [m for m in memories if str(getattr(m, "confidence_code", "")).upper() == "LOW"]
    if not low_items:
        return "[THRESHOLD_GATE] status=PASS"
    cues = ", ".join(m.cue_text for m in low_items[:3])
    return f"[THRESHOLD_GATE] status=FAIL (LOW: {cues}) - 재조사·보수적 검증 우선, [임계값 미달·잠정 참고] 표기"

def build_controlled_prompt(
    *,
    base_prompt: str,
    recalled_memories: list[Harness2ExperienceMemory],
    state: dict[str, Any],
) -> str:
    """회상된 harness2 메모리와 현재 실행 상태를 반영해 제어용 프롬프트를 생성한다.

    주의점:
        - step_count가 max_steps에 도달하면 'report' 또는 'end'로 수렴하도록 프롬프트에 명시해
          무한 루프를 방지한다.
    """
    step_count = int(state.get("step_count", 0))
    max_steps = int(state.get("max_steps", 4))
    memory_lines: list[str] = []
    for m in recalled_memories:
        verdict_info = summarize_verdict_feedback(m.verdict_json)
        memory_lines.append(
            f"- [cue: {m.cue_text} | confidence: {m.confidence_code} | verdict: {verdict_info['latest_verdict']}] "
            f"lesson: {m.lesson_text} || {verdict_info['guidance_note']}"
        )
    memory_block = "\n".join(memory_lines) if memory_lines else "- (관련 과거 메모리 없음)"

    return (
        f"{base_prompt.strip()}\n\n"
        f"[HARNESS2_RECALLED_MEMORY_AND_VERDICT]\n{memory_block}\n\n"
        f"[CONTROL_STATE]\n"
        f"current_stage={state.get('current_stage', 'init')}\n"
        f"step_count={step_count}/{max_steps}\n"
        f"has_research={bool(state.get('research_data'))}\n"
        f"has_analysis={bool(state.get('analysis_result'))}\n"
        f"allowed_next_steps={list(ALLOWED_NEXT_STEPS)}\n"
        f"{_threshold_failure_directive(recalled_memories)}\n"
        f"instruction=사후 검증(HELPED/HURT/NEUTRAL/PENDING)과 메모리 교훈, 현재 데이터 충족도를 바탕으로 "
        f"다음 단계와 수정된 지시문을 결정하라."
    )


def decide_next_step_with_llm(
    *,
    prompt: str,
    state: dict[str, Any],
    llm_decider: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    recalled_memories: list[Harness2ExperienceMemory] | None = None,
) -> dict[str, Any]:
    """LLM 콜백(또는 기본 제어기)을 통해 다음 노드와 갱신된 프롬프트를 결정한다.

    반환:
        {'next_step': NextStep, 'active_prompt': str, 'step_count': int}
    """
    step_count = int(state.get("step_count", 0)) + 1
    max_steps = int(state.get("max_steps", 4))

    if step_count >= max_steps:
        fallback_next: NextStep = "report" if state.get("analysis_result") else "end"
        return {
            "next_step": fallback_next,
            "active_prompt": f"{prompt}\n[FORCE_CONVERGE] 최대 반복({max_steps}) 도달로 수렴 단계({fallback_next})로 이동.",
            "step_count": step_count,
        }

    if llm_decider is not None:
        raw_decision = llm_decider(prompt, state)
        if isinstance(raw_decision, dict) and raw_decision:
            candidate = str(raw_decision.get("next_step", "")).strip().lower()
            next_step: NextStep = candidate if candidate in ALLOWED_NEXT_STEPS else "analysis"  # type: ignore[assignment]
            updated_prompt = str(raw_decision.get("updated_prompt") or prompt)
            return {
                "next_step": next_step,
                "active_prompt": updated_prompt,
                "step_count": step_count,
            }

    # llm_decider 미주입 시 사후 검증(HURT 여부)과 상태 충족도를 함께 고려해 다음 단계를 결정한다.
    has_hurt_memory = any(
        summarize_verdict_feedback(m.verdict_json)["latest_verdict"] == "HURT"
        for m in (recalled_memories or [])
    )
    has_low_confidence = any(str(getattr(m, "confidence_code", "")).upper() == "LOW" for m in (recalled_memories or []))
    if not state.get("research_data"):
        default_next: NextStep = "research"
    elif has_hurt_memory and not state.get("reverified_after_hurt"):
        default_next = "research"
    elif has_low_confidence and not state.get("reverified_after_threshold_fail"):
        default_next = "research"
    elif not state.get("analysis_result"):
        default_next = "analysis"
    elif not state.get("report_text"):
        default_next = "report"
    else:
        default_next = "end"

    return {
        "next_step": default_next,
        "active_prompt": prompt,
        "step_count": step_count,
    }


def build_harness2_controlled_graph(
    *,
    state_schema: Any,
    memory_store: Harness2MemoryStore,
    base_prompt: str,
    research_node: Callable[[Any], dict[str, Any]],
    analysis_node: Callable[[Any], dict[str, Any]],
    report_node: Callable[[Any], dict[str, Any]],
    llm_decider: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
):
    """메모리 회상 + 프롬프트 수정 + LLM 조건부 분기가 결합된 LangGraph를 컴파일한다."""
    from langgraph.graph import END, START, StateGraph

    def controller_node(state: dict[str, Any]) -> dict[str, Any]:
        query_text = " ".join(
            str(part)
            for part in (
                state.get("market_cue", ""),
                state.get("query", ""),
                state.get("current_stage", ""),
            )
            if part
        )
        recalled = memory_store.recall(query_text)
        verdict_summaries = [summarize_verdict_feedback(m.verdict_json) for m in recalled]
        controlled_prompt = build_controlled_prompt(
            base_prompt=base_prompt,
            recalled_memories=recalled,
            state=state,
        )
        decision = decide_next_step_with_llm(
            prompt=controlled_prompt,
            state=state,
            llm_decider=llm_decider,
            recalled_memories=recalled,
        )
        return {
            "active_prompt": decision["active_prompt"],
            "next_step": decision["next_step"],
            "step_count": decision["step_count"],
            "recalled_lessons": [m.lesson_text for m in recalled],
            "verdict_summaries": verdict_summaries,
        }

    def _route_from_controller(state: dict[str, Any]) -> str:
        step = str(state.get("next_step", "end")).lower()
        return step if step in ALLOWED_NEXT_STEPS else "end"

    workflow = StateGraph(state_schema)
    workflow.add_node("controller", controller_node)
    workflow.add_node("research", research_node)
    workflow.add_node("analysis", analysis_node)
    workflow.add_node("report", report_node)

    workflow.add_edge(START, "controller")
    workflow.add_conditional_edges(
        "controller",
        _route_from_controller,
        {
            "research": "research",
            "analysis": "analysis",
            "report": "report",
            "end": END,
        },
    )
    workflow.add_edge("research", "controller")
    workflow.add_edge("analysis", "controller")
    workflow.add_edge("report", "controller")

    return workflow.compile()


def format_verdict_report_section(
    memories: list[Harness2ExperienceMemory],
    *,
    max_items: int = 3,
) -> str:
    """회상된 경험 메모리의 verdict_json 교훈을 보고서 요약 텍스트 블록으로 포맷한다."""
    if not memories or max_items <= 0:
        return ""
    lines = ["[사후 검증(verdict_json) 교훈 반영]"]
    for mem in memories[:max_items]:
        info = summarize_verdict_feedback(mem.verdict_json)
        verdict = info["latest_verdict"]
        excess = info["latest_excess_pp"]
        excess_str = f"{excess:+.1f}%p" if isinstance(excess, (int, float)) else "미측정"
        lines.append(f"- [{verdict} · {excess_str}] {mem.cue_text}: {mem.lesson_text}")
    return "\n".join(lines)


def compose_daily_report_from_store(
    base_report: str,
    *,
    query: str = "",
    store: Harness2MemoryStore | None = None,
    max_items: int = 3,
    chunk_limit: int = 3800,
) -> str:
    """메모리 스토어에서 관련 교훈을 회상해 일일 보고서 본문에 안전하게 결합한다."""
    active_store = store or Harness2MemoryStore([])
    recalled = active_store.recall(query.strip() or "시장", limit=max_items)
    return build_report_with_verdict_feedback(
        base_report,
        recalled,
        max_items=max_items,
        chunk_limit=chunk_limit,
    )


def build_report_with_verdict_feedback(
    base_report: str,
    memories: list[Harness2ExperienceMemory],
    *,
    max_items: int = 3,
    chunk_limit: int = 3800,
) -> str:
    """기존 일일 보고서 본문 뒤에 사후 검증(verdict_json) 요약 블록을 안전하게 결합한다."""
    clean_report = (base_report or "").rstrip()
    section = format_verdict_report_section(memories, max_items=max_items)
    if not section:
        return clean_report
    if not clean_report:
        return section[:chunk_limit] if chunk_limit > 0 else section
    combined = f"{clean_report}\n\n{section}"
    if chunk_limit > 0 and len(combined) > chunk_limit:
        return clean_report
    return combined
