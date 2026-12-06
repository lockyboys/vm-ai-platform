"""클릭 실패 이유 증빙(⑤) + 강제 클릭 재시도(⑥) 검증 (LuckyBoys 2026-11-21 "⑤와 ⑥을 함께 해").

배경: 메리츠 11/20 23:46 'start_call_page=…/disclosure.do; list_keys=…directPdMngList(pdCd,pdNo,pdNmSt,mktCd);
  click_failures=2'. ②(보이는 요소 먼저)를 넣어도 클릭이 모두 실패했는데 이유가 증빙에 없었다.
수정:
 ⑤ 실패한 클릭마다 '요소 글자(12자):1차 오류/2차 오류'를 남긴다(click_errors, 최대 3개).
    오류 종류는 Playwright 메시지로 분류: intercepted(다른 요소가 가림)·not_visible·offscreen·detached·그 외 예외 이름.
 ⑥ 일반 클릭이 실패하면 강제 클릭(force=True)을 한 번 더 시도한다.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"


class TimeoutError(Exception):  # noqa: A001 - Playwright 예외 이름 흉내
    """Playwright TimeoutError 와 같은 이름의 가짜 예외."""


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_click_errors", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_click_error_reason_is_recorded():
    """재현: 가림·시간 초과 이유가 짧게 남는다(수정 전에는 함수가 없음)."""
    note = load().click_error_note(
        {"index": 3, "text": "무배당 메리츠 건강보험 상품"},
        Exception("<div class=dim> intercepts pointer events"), TimeoutError("Timeout 10000ms exceeded"))
    assert note == "무배당 메리츠 건강보험:intercepted/TimeoutError"      # 글자 12자까지


@pytest.mark.parametrize("message, kind", [
    ("element is not visible", "not_visible"),
    ("Element is outside of the viewport", "offscreen"),
    ("Element is not attached to the DOM", "detached"),
    ("element was detached from the DOM", "detached"),
])
def test_error_kinds(message, kind):
    """Playwright 오류 문구별 분류."""
    note = load().click_error_note({"index": 1, "text": "A"}, Exception(message), Exception(message))
    assert note == f"A:{kind}/{kind}"


def test_empty_text_uses_question_mark():
    """요소 글자가 없으면 '?'."""
    assert load().click_error_note({"index": 1, "text": ""}, ValueError("x"), ValueError("y")) == "?:ValueError/ValueError"


@pytest.mark.parametrize("element, first, second", [
    (None, Exception("a"), Exception("b")),
    ({"index": 1, "text": "A"}, "a", Exception("b")),
    ({"index": 1, "text": "A"}, Exception("a"), None),
])
def test_click_error_note_bad_input(element, first, second):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().click_error_note(element, first, second)


def test_click_errors_in_message():
    """실패 오류에 click_errors 가 최대 3개 남는다."""
    module = load()
    text = module.describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=1, best_scores=[2],
                                     click_failures=4,
                                     click_errors=["A:intercepted/TimeoutError", "B:x/y", "C:x/y", "D:x/y"])
    assert "click_errors=[A:intercepted/TimeoutError, B:x/y, C:x/y]" in text
    assert "D:x/y" not in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


@pytest.mark.parametrize("bad", ["A", [1], [""]])
def test_click_errors_bad_input(bad):
    """잘못된 click_errors 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[1], click_errors=bad)


def test_capture_run_wiring():
    """capture_run: 강제 클릭 재시도·실패 이유 기록·오류 전달."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert 'page.click(selector, timeout=_SETTINGS["click_wait_ms"], force=True)' in src
    assert "click_errors.append(click_error_note(element, first_error, second_error))" in src
    assert "click_errors=click_errors" in src
