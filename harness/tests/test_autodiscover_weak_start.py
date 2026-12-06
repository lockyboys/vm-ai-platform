"""①: 시작 페이지가 화면과 거의 안 맞으면 메뉴를 따라가기 (LuckyBoys 2026-11-21 "①과 ②를 진행 해").

배경: 메리츠 11/21 06:59 반복 실행기 4회 모두 'start=…/company.do; best_scores=[0, 1]; clicked_lists=0; hops=[]'.
  시작 페이지에 JSON 응답이 있으면 메뉴 이동을 하지 않아, 목록 화면이 아닌 페이지에서 멈췄다.
수정: start_page_is_weak(응답 목록 첫 항목과 화면 요소의 최고 점수 < config start_link_min_score)면 메뉴 키워드를 따라간다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
CALLS = [{"path": "/rpc", "body": {"id": "A"},
          "response": {"body": {"rows": [{"pdNm": "건강보험 플러스", "pdCd": "P001"}]}}}]


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_weak_start", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_page_without_matching_elements_is_weak():
    """재현: 화면에 목록 항목 글자가 없으면 '약한 시작 페이지'(메뉴를 따라가야 함)."""
    elements = [{"index": 0, "text": "회사소개", "attrs": {}}, {"index": 1, "text": "대메뉴 바로가기", "attrs": {}}]
    assert load().start_page_is_weak(CALLS, elements, "약관", 2) is True


def test_page_showing_list_items_is_not_weak():
    """화면에 목록 항목이 보이면 약하지 않다(예전처럼 바로 목록으로 내려감)."""
    module = load()
    elements = [{"index": 0, "text": "건강보험 플러스", "attrs": {"data-cd": "P001"}}]
    score = max(module.score_element(CALLS[0]["response"]["body"]["rows"][0], e) for e in elements)
    assert module.start_page_is_weak(CALLS, elements, "약관", score) is False


def test_document_signal_or_no_calls_is_not_weak():
    """문서(.pdf) 신호가 있거나 응답이 없으면 이 판정은 쓰지 않는다(False)."""
    module = load()
    pdf_calls = [{"path": "/rpc", "response": {"rows": [{"file": "a.pdf"}]}}]
    assert module.start_page_is_weak(pdf_calls, [], "약관", 2) is False
    assert module.start_page_is_weak([], [], "약관", 2) is False


@pytest.mark.parametrize("calls, elements, keyword, min_score", [
    (None, [], "약관", 2), (CALLS, None, "약관", 2), (CALLS, [], "", 2), (CALLS, [], "약관", -1), (CALLS, [], "약관", True),
])
def test_bad_input(calls, elements, keyword, min_score):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().start_page_is_weak(calls, elements, keyword, min_score)


def test_capture_run_wiring_and_config():
    """capture_run 이 첫 페이지에서 약한지 보고 메뉴를 따라가며, 기준 점수는 config 에서 읽는다."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert "or (not hops and start_page_is_weak(" in src
    assert 'int(_SETTINGS["start_link_min_score"])' in src
    sys.path.insert(0, str(ROOT))
    import config
    value = config.PROFILE_AUTODISCOVER["start_link_min_score"]
    assert isinstance(value, int) and value >= 1
