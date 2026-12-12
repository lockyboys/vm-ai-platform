"""자가 수리 3가지 보강 검증 (LuckyBoys 2026-11-16 "목록 단계 증빙 / OLLAMA 지어내기 경고 / 2라운드 계획 무효 파악").

1) 목록 단계 증빙: 'no '약관' PDF reached within N clicks' 오류에 시작 페이지·메뉴 이동·내려간 목록 경로·클릭 수를 붙인다.
   앞부분 문구는 그대로 둔다(실패 유형 서명·분류가 바뀌지 않게).
2) 지어내기 경고: 모든 페르소나 단계 메시지에 '도구는 실제 호출로만, <tool_code>/<tool_output> 흉내 금지' 경고를 넣는다.
   (11/14 수리 기록: ollama 가 가짜 sha256 'a1b2c3d4…'·가짜 소스를 지어내 NO_CHANGE)
3) 2라운드 PLAN_INVALID 원인: ORCHESTRATOR 가 '**PLAN: ARCHITECT, BUG_HUNTER, TESTER, PARTNER**' 처럼
   마크다운 굵게(**)로 감싸 써서 'PLAN:' 으로 시작하는 줄을 못 찾았다(11/14·11/15 같은 출력). 꾸밈 기호를 벗겨 읽는다.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUTODISCOVER = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
ALLOWED = ["ARCHITECT", "BUG_HUNTER", "TESTER", "PARTNER", "REVIEWER"]


def load(path, name):
    """파일 경로로 모듈을 로드한다."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- 1) 목록 단계 증빙 -------------------------------------------------------------
def test_reproduce_list_stop_message_has_path_evidence():
    """재현: 오류에 시작 페이지·메뉴 이동·목록 경로·클릭 수가 들어간다(수정 전에는 한 줄뿐)."""
    module = load(AUTODISCOVER, "pa_list_stop")
    text = module.describe_list_stop("약관", "https://www.example-insurer.test/disclosure.do",
                                     [{"from": "https://www.example-insurer.test/", "text": "공시실", "action": "goto"}],
                                     ["/menu.json", "/product/list.do"], 2)
    assert text.startswith("no '약관' PDF reached within ")                   # 서명·분류 유지
    for part in ("start=https://www.example-insurer.test/disclosure.do", "공시실", "/product/list.do", "clicked_lists=2"):
        assert part in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


def test_list_stop_signature_is_unchanged():
    """실패 서명(숫자·따옴표 값 제거)의 앞부분이 예전과 같아야 '같은 유형' 비교가 깨지지 않는다."""
    module = load(AUTODISCOVER, "pa_list_stop2")
    text = module.describe_list_stop("약관", "https://a.test/", [], [], 0)
    assert module.failure_signature("ValueError: " + text).startswith("ValueError: no _ PDF reached within _ clicks")


@pytest.mark.parametrize("args", [
    ("", "https://a.test/", [], [], 0), ("약관", None, [], [], 0), ("약관", "https://a.test/", None, [], 0),
    ("약관", "https://a.test/", [], "x", 0), ("약관", "https://a.test/", [], [], -1), ("약관", "https://a.test/", [], [], True),
])
def test_list_stop_rejects_bad_input(args):
    """잘못된 입력(빈 키워드·주소 없음·목록 아님·음수/bool 클릭 수)은 ValueError."""
    with pytest.raises(ValueError):
        load(AUTODISCOVER, "pa_list_stop3").describe_list_stop(*args)


# --- 2) 지어내기 경고 ---------------------------------------------------------------
def test_reproduce_step_message_warns_against_fabricated_tool_results():
    """재현: 단계 메시지에 도구 흉내 금지 경고가 있어야 한다(수정 전에는 없음)."""
    chain = load(ROOT / "harness/mcp/agents/persona_repair_chain.py", "prc_warning")
    text = chain._human_message("실패 작업", [], "이번 단계 지시")
    for part in ("<tool_code>", "<tool_output>", "실제 도구 호출", "지어내지"):
        assert part in text


# --- 3) PLAN 줄 꾸밈 기호 --------------------------------------------------------------
@pytest.mark.parametrize("line", [
    "**PLAN: ARCHITECT, BUG_HUNTER, TESTER, PARTNER**",       # 11/14·11/15 실제 출력
    "`PLAN: ARCHITECT, BUG_HUNTER, TESTER, PARTNER`",
    "### PLAN: ARCHITECT, BUG_HUNTER, TESTER, PARTNER",
    "- PLAN: ARCHITECT → BUG_HUNTER → TESTER → PARTNER",
])
def test_reproduce_decorated_plan_line_is_read(line):
    """재현: 마크다운 꾸밈이 붙은 PLAN 줄도 읽는다(수정 전에는 None → PLAN_INVALID)."""
    source = load(ROOT / "common/persona_source.py", "persona_source_plan")
    parser = next(v for v in vars(source).values() if isinstance(v, type) and hasattr(v, "parse_plan_line"))
    selected, ignored = parser.parse_plan_line(object.__new__(parser), f"계획 설명\n\n{line}", ALLOWED, 5)
    assert selected == ["ARCHITECT", "BUG_HUNTER", "TESTER", "PARTNER"] and ignored == []


def test_plain_plan_line_keeps_old_behavior():
    """꾸밈 없는 PLAN 줄은 예전과 같다(회귀 방지). 줄이 없으면 (None, [])."""
    source = load(ROOT / "common/persona_source.py", "persona_source_plan2")
    parser = next(v for v in vars(source).values() if isinstance(v, type) and hasattr(v, "parse_plan_line"))
    obj = object.__new__(parser)
    assert parser.parse_plan_line(obj, "PLAN: TESTER, PARTNER", ALLOWED, 5) == (["TESTER", "PARTNER"], [])
    assert parser.parse_plan_line(obj, "계획 줄 없음", ALLOWED, 5) == (None, [])
