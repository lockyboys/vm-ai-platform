"""보이는 요소 먼저 클릭(②) + 시작 응답을 받은 페이지 증빙(④) 검증 (LuckyBoys 2026-11-19 "②와 ④를 함께 해 줘").

배경: 메리츠 11/18 22:39 'list_keys=body.tempList(...) | body.directPdMngList(pdCd,pdNo,pdNmSt,mktCd); click_failures=2'.
  상품 목록 같은 응답은 잡았지만 클릭이 모두 실패했고(11/18 21:05 에는 '대메뉴 바로가기' 링크를 클릭하다 시간 초과),
  그 응답을 공시실 페이지에서 받았는지 첫 화면에서 받았는지 알 수 없었다.
수정:
 ② 화면에 안 보이는 요소(hidden)·건너뛰기 링크(config.PROFILE_AUTODISCOVER["skip_link_keywords"])는 클릭 후보 뒤로 미룬다.
    (javascript:void 자체는 SPA 메뉴가 흔히 쓰므로 기준으로 삼지 않는다)
 ④ 응답마다 받은 페이지 주소(page_url)를 기록하고, 실패 오류에 시작 응답의 페이지(start_call_page)를 남긴다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"
SKIP = ["바로가기", "skip"]


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_visible_first", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_skip_link_goes_last():
    """재현: '대메뉴 바로가기' 같은 건너뛰기 링크는 뒤로(수정 전에는 함수가 없음)."""
    rank = load().click_rank
    skip_link = {"index": 1, "text": "대메뉴 바로가기", "attrs": {"href": "javascript:void(0)"}}
    product = {"index": 7, "text": "건강보험", "attrs": {"href": "javascript:void(0)"}}
    assert rank(skip_link, SKIP) == 1
    assert rank(product, SKIP) == 0                         # javascript:void 만으로는 미루지 않는다
    ordered = sorted([skip_link, product], key=lambda e: rank(e, SKIP))
    assert ordered[0] is product


def test_hidden_element_goes_last():
    """화면에 안 보이는 요소는 뒤로."""
    rank = load().click_rank
    assert rank({"index": 2, "text": "상품A", "attrs": {}, "hidden": True}, SKIP) == 1
    assert rank({"index": 3, "text": "상품B", "attrs": {}, "hidden": False}, SKIP) == 0
    assert rank({"index": 4, "text": "Skip to content", "attrs": {}}, SKIP) == 1   # 대소문자 무시


@pytest.mark.parametrize("element, keywords", [
    (None, SKIP), ("x", SKIP), ({"index": 1, "text": "a", "attrs": {}}, None), ({"index": 1, "text": "a"}, ["", "x"]),
])
def test_click_rank_bad_input(element, keywords):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().click_rank(element, keywords)


def test_start_call_page_is_reported():
    """④: 시작 응답을 받은 페이지가 실패 오류에 남는다."""
    module = load()
    text = module.describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=1, best_scores=[2],
                                     start_call_page="https://www.example-insurer.test/")
    assert "start_call_page=https://www.example-insurer.test/" in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


@pytest.mark.parametrize("bad", [3, ""])
def test_start_call_page_bad_input(bad):
    """잘못된 start_call_page 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[1], start_call_page=bad)


def test_capture_run_wiring():
    """capture_run 연결: 보이는지 기록·후보 정렬·응답 페이지 기록·오류 전달."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert "hidden" in src.split('_COLLECT_JS = """')[1].split('"""')[0]
    assert 'key=lambda e: click_rank(e, _SETTINGS["skip_link_keywords"])' in src
    assert '"page_url": _frame_url(request)' in src
    assert 'start_call_page=str(chain[0].get("page_url") or "?")' in src


def test_config_has_skip_keywords():
    """건너뛰기 링크 키워드는 루트 config 에만 둔다(공통 지침 4번)."""
    sys.path.insert(0, str(ROOT))
    import config
    words = config.PROFILE_AUTODISCOVER["skip_link_keywords"]
    assert isinstance(words, list) and words and all(isinstance(w, str) and w for w in words)
