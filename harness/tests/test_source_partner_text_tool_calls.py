"""PARTNER 그래프가 '글자로 쓴 도구 호출'(<tool_code>이름(키=값)</tool_code>)도 실행하는지 검증한다.

배경(2026-12-06 실측): gemma4 계열 Ollama 모델은 native tool_calls 대신 본문에
<tool_code>read_repair_source(file_path="...")</tool_code> 를 글자로 출력한다.
그래서 도구가 한 번도 실행되지 않고 GraphRecursionError(20회)로 자가 수리가 끝났다.
"""
from __future__ import annotations

import asyncio

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.tools import tool

from harness.mcp.agents.source_partner_agent import (
    _text_tool_calls,
    build_source_partner_graph,
)

# 테스트용 도구 이름 집합(실제 자가 수리 도구 이름 형식과 같게 둔다)
_NAMES = {"read_repair_source", "search_source"}


# ---------------------------------------------------------------------------
# 1) 정상 입력: 글자 도구 호출을 tool_calls 형식으로 바꾼다
# ---------------------------------------------------------------------------
def test_parse_single_call_with_keyword_args():
    text = '<tool_code>\nread_repair_source(file_path="a/b.py", max_lines=40)\n</tool_code>'
    calls = _text_tool_calls(text, _NAMES)
    assert len(calls) == 1
    assert calls[0]["name"] == "read_repair_source"
    assert calls[0]["args"] == {"file_path": "a/b.py", "max_lines": 40}
    assert calls[0]["id"]  # ToolNode가 ToolMessage를 붙이려면 id가 꼭 있어야 한다


def test_parse_multiple_blocks_and_lines():
    text = (
        "먼저 읽겠습니다.<tool_code>search_source(query=\"safe_pdf_name\")</tool_code>"
        "<tool_code>read_repair_source(file_path=\"x.py\")\nsearch_source(query=\"y\")</tool_code>"
    )
    names = [c["name"] for c in _text_tool_calls(text, _NAMES)]
    assert names == ["search_source", "read_repair_source", "search_source"]
    ids = [c["id"] for c in _text_tool_calls(text, _NAMES)]
    assert len(set(ids)) == 3  # 호출마다 id가 달라야 결과가 섞이지 않는다


# ---------------------------------------------------------------------------
# 2) 잘못된 입력: 무엇이든 실행하지 않고 빈 목록을 돌려준다
# ---------------------------------------------------------------------------
def test_bad_inputs_return_empty():
    bad = [
        "",                                                     # 빈 문자열
        None,                                                   # 문자열이 아님
        "read_repair_source(file_path='a.py')",                # 태그 밖 글자는 무시
        "<tool_code>unknown_tool(x=1)</tool_code>",             # 묶이지 않은 도구 이름
        "<tool_code>read_repair_source(</tool_code>",           # 문법 오류
        "<tool_code>read_repair_source('a.py')</tool_code>",    # 위치 인자(키 이름 모름)
        "<tool_code>read_repair_source(file_path=open('x'))</tool_code>",  # 리터럴 아닌 값
        "<tool_code>os.system(cmd='rm -rf /')</tool_code>",     # 속성 호출
        "<tool_code>import os</tool_code>",                    # 호출 아닌 문장
    ]
    for text in bad:
        assert _text_tool_calls(text, _NAMES) == [], text


# ---------------------------------------------------------------------------
# 3) 문제 재현: 그래프가 글자 도구 호출을 실제 도구로 실행하고 끝난다
# ---------------------------------------------------------------------------
_CALLED: list[str] = []


@tool
def read_repair_source(file_path: str) -> str:
    """테스트용 읽기 도구: 호출 기록만 남긴다."""
    _CALLED.append(file_path)
    return f"content of {file_path}"


class _FakeModel:
    """첫 응답은 글자 도구 호출, 두 번째 응답은 최종 답변을 돌려주는 가짜 모델."""

    def __init__(self):
        self.replies = [
            AIMessage(content='<tool_code>read_repair_source(file_path="t.py")</tool_code>'),
            AIMessage(content="완료"),
        ]
        self.seen: list = []

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        self.seen.append(messages)
        return self.replies.pop(0)


def test_graph_runs_text_tool_call():
    _CALLED.clear()
    model = _FakeModel()
    graph = build_source_partner_graph(model=model, tools=[read_repair_source], system_prompt="t")
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="고쳐")]},
                                       {"recursion_limit": 6}))
    assert _CALLED == ["t.py"]                     # 도구가 실제로 실행됐다
    assert result["messages"][-1].content == "완료"  # 무한 반복 없이 끝났다
    # 두 번째 모델 호출에는 도구 결과(ToolMessage)가 들어가 있어야 한다
    assert any(getattr(m, "type", "") == "tool" for m in model.seen[1])
