"""메뉴를 따라가며 받은 응답에서 '여러 페이지에 반복되는 공통 데이터'(메뉴 JSON 등)를 빼는 규칙 검증.

배경(LuckyBoys 2026-11-15): 공식 사이트 첫 화면·공시실 화면이 모두 메뉴 데이터(같은 경로 JSON)를 불러와
    '목록을 불렀다'만으로 멈추면 메뉴 JSON 을 문서 목록으로 착각한다. 사이트 비종속 규칙:
    페이지마다 받은 응답을 나눠(page_marks = 각 페이지 시작 시점의 calls 길이), 2개 이상 페이지에서
    나온 경로는 공통 데이터로 보고 뺀다. 한 페이지에서만 나온 응답이 그 페이지의 내용이다.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def load_module():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("profile_autodiscover_content", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def call(path):
    """응답 1건(경로만 의미 있음)."""
    return {"path": path, "response": {"list": [1]}}


def test_reproduce_menu_json_repeated_on_pages_is_removed():
    """재현: 첫 화면·공시실 화면 모두 /menu.json 을 부르면 공통 데이터로 빼고, 상품 목록만 남긴다."""
    calls = [call("/menu.json"), call("/menu.json"), call("/product/list.do")]
    # 페이지1 시작=0(첫 화면), 페이지2 시작=1(공시실 → menu + product)
    assert [c["path"] for c in load_module().content_calls(calls, [0, 1])] == ["/product/list.do"]


def test_single_page_keeps_everything():
    """페이지가 하나뿐이면 아무것도 빼지 않는다(기존 사이트 동작 유지)."""
    calls = [call("/a.do"), call("/b.do")]
    assert load_module().content_calls(calls, [0]) == calls


def test_all_repeated_returns_empty():
    """모든 경로가 반복되면 내용 응답이 없다(빈 목록)."""
    calls = [call("/menu.json"), call("/menu.json")]
    assert load_module().content_calls(calls, [0, 1]) == []


@pytest.mark.parametrize("calls, marks", [
    (None, [0]), ("x", [0]), ([call("/a")], None), ([call("/a")], [1, 0]), ([call("/a")], [-1]),
    ([call("/a")], [0, 5]), ([call("/a")], ["0"]),
])
def test_bad_input_is_rejected(calls, marks):
    """잘못된 입력(목록 아님, 표시가 음수·역순·범위 밖·정수 아님)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().content_calls(calls, marks)
