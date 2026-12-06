"""클릭 뒤 일어난 일 증빙(⑦) 검증 (LuckyBoys 2026-11-21 "⑦부터 진행 해").

배경: 메리츠 11/21 00:21 'clicked_lists=2; click_failures=0; chain=['/json.smart']'.
  강제 클릭(⑥)으로 클릭은 성공했지만 새 JSON 요청이 없어 다음 단계로 못 내려갔다. 클릭 뒤 무슨 일이 있었는지 증빙이 없었다.
수정: 클릭마다 '요소 글자(12자):url=Y/N,pop=새 창 수,req=요청 수,json=JSON 응답 수'를 남긴다(click_notes, 최대 3개).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_click_notes", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_click_outcome_is_recorded():
    """재현: 클릭 뒤 주소 변화·새 창·요청 수가 남는다(수정 전에는 함수가 없음)."""
    note = load().click_note({"index": 5, "text": "무배당 건강보험 상품 안내"}, False, 1, 3, 0)
    assert note == "무배당 건강보험 상품 :url=N,pop=1,req=3,json=0"


def test_url_changed_flag():
    """주소가 바뀌면 url=Y, 글자가 없으면 '?'."""
    assert load().click_note({"index": 1, "text": ""}, True, 0, 0, 1) == "?:url=Y,pop=0,req=0,json=1"


@pytest.mark.parametrize("args", [
    (None, False, 0, 0, 0),                 # 요소 dict 아님
    ({"text": "A"}, "N", 0, 0, 0),          # url_changed bool 아님
    ({"text": "A"}, False, -1, 0, 0),       # 음수
    ({"text": "A"}, False, 0, True, 0),     # bool 숫자
    ({"text": "A"}, False, 0, 0, 1.5),      # 정수 아님
])
def test_click_note_bad_input(args):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().click_note(*args)


def test_click_notes_in_message():
    """실패 오류에 click_notes 가 최대 3개 남는다."""
    module = load()
    notes = [f"상품{i}:url=N,pop=0,req=2,json=0" for i in range(5)]
    text = module.describe_list_stop("약관", START, [], ["/rpc"], 2, lists_found=2, best_scores=[1, 2],
                                     click_notes=notes)
    assert "click_notes=[상품0:url=N,pop=0,req=2,json=0, 상품1:url=N,pop=0,req=2,json=0, 상품2:" in text
    assert "상품3:" not in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


@pytest.mark.parametrize("bad", ["A", [1], [""]])
def test_click_notes_bad_input(bad):
    """잘못된 click_notes 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[1], click_notes=bad)


def test_capture_run_wiring():
    """capture_run: 클릭 전 상태 저장·클릭 뒤 기록·오류 전달."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert "pages_before = len(page.context.pages)" in src
    assert "click_notes.append(click_note(element, page.url != url_before," in src
    assert "click_notes=click_notes" in src
