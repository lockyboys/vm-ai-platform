"""sps_main_orchestrator.py의 Ollama -> Gemini -> OpenAI 자동 폴백 체인을 검증한다."""
from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage, HumanMessage

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import common.llm_provider as llm_provider  # noqa: E402
MODULE = importlib.import_module("FastAPI.LangGraph.sps_main_orchestrator")


class _StubModel:
    """테스트용 채팅 모델 대역: 성공 응답 또는 지정 예외를 발생시킨다."""

    def __init__(self, name: str, calls: list[str], error: Exception | None = None, delay: float = 0.0):
        self.name = name
        self.calls = calls
        self.error = error
        self.delay = delay

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        self.calls.append(self.name)
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return AIMessage(content=f"{self.name}_OK")


def test_orchestrator_uses_ollama_first_when_available(monkeypatch):
    """1순위 Ollama가 정상이면 Gemini/OpenAI를 호출하지 않아야 한다."""
    calls: list[str] = []
    monkeypatch.setattr(
        MODULE,
        "ChatGoogleGenerativeAI",
        lambda *a, **kw: _StubModel("gemini", calls),
    )
    monkeypatch.setattr(
        llm_provider,
        "create_chat_model",
        lambda provider, **kw: _StubModel(provider, calls),
    )

    graph = MODULE.create_agent_graph()
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="상태 확인")]}))
    assert result["messages"][-1].content == "ollama_OK"
    assert calls == ["ollama"]


def test_orchestrator_falls_back_ollama_to_gemini_to_openai(monkeypatch):
    """Ollama와 Gemini가 모두 실패하면 3순위 OpenAI로 폴백해야 한다."""
    calls: list[str] = []
    monkeypatch.setattr(
        MODULE,
        "ChatGoogleGenerativeAI",
        lambda *a, **kw: _StubModel("gemini", calls, error=RuntimeError("403 PERMISSION_DENIED")),
    )

    def _fake_create(provider: str, **kw):
        if provider == "ollama":
            return _StubModel("ollama", calls, error=ConnectionError("ollama down"))
        return _StubModel("openai", calls)

    monkeypatch.setattr(llm_provider, "create_chat_model", _fake_create)

    graph = MODULE.create_agent_graph()
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="수집 실행")]}))
    assert result["messages"][-1].content == "openai_OK"
    assert calls == ["ollama", "gemini", "openai"]


def test_orchestrator_falls_back_when_ollama_times_out(monkeypatch):
    """1순위 Ollama가 제한 시간을 넘기면 즉시 Gemini/OpenAI로 폴백해야 한다."""
    calls: list[str] = []
    monkeypatch.setattr(MODULE.config, "SPS_MAIN_ORCHESTRATOR_OLLAMA_TIMEOUT_SECONDS", 0.05, raising=False)
    monkeypatch.setattr(
        MODULE,
        "ChatGoogleGenerativeAI",
        lambda *a, **kw: _StubModel("gemini", calls, error=RuntimeError("403 PERMISSION_DENIED")),
    )

    def _fake_create(provider: str, **kw):
        if provider == "ollama":
            return _StubModel("ollama", calls, delay=1.0)
        return _StubModel("openai", calls)

    monkeypatch.setattr(llm_provider, "create_chat_model", _fake_create)

    graph = MODULE.create_agent_graph()
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="타임아웃 폴백")]}))
    assert result["messages"][-1].content == "openai_OK"
    assert calls == ["ollama", "gemini", "openai"]


def test_orchestrator_raises_when_all_providers_fail(monkeypatch):
    """Ollama·Gemini·OpenAI가 모두 실패하면 마지막 예외를 그대로 올려야 한다."""
    calls: list[str] = []
    monkeypatch.setattr(
        MODULE,
        "ChatGoogleGenerativeAI",
        lambda *a, **kw: _StubModel("gemini", calls, error=RuntimeError("gemini fail")),
    )

    def _fake_create(provider: str, **kw):
        if provider == "ollama":
            return _StubModel("ollama", calls, error=ConnectionError("ollama fail"))
        return _StubModel("openai", calls, error=RuntimeError("openai fail"))

    monkeypatch.setattr(llm_provider, "create_chat_model", _fake_create)

    graph = MODULE.create_agent_graph()
    with pytest.raises(RuntimeError, match="openai fail"):
        asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="실패 테스트")]}))
    assert calls == ["ollama", "gemini", "openai"]
