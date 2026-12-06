"""메뉴 따라가기 보강 검증: 사이트 첫 화면 되돌아가기 + '문서 목록 신호' 판정 (사이트 비종속).

배경(LuckyBoys 2026-11-15, 실측 failure_20261115T214659_choice0.json)
    안내 페이지의 유일한 키워드 메뉴('공시실', href="#")를 눌러도 화면이 바뀌지 않아
    hops=[공시실 click] 뒤 후보가 없어 멈췄다. 사이트 첫 화면에는 공시실 진짜 주소 링크가 있었다.
    또 첫 화면·공시실 화면은 메뉴 데이터(JSON)를 불러오므로 '목록을 불렀다'만으로 멈추면 메뉴 JSON 을
    문서 목록으로 착각한다.
규칙(사이트 이름·URL 하드코딩 없음)
    ① 고를 메뉴가 없으면 site_home(현재 주소) = 'scheme://호스트/' 로 한 번 가서 이어 찾는다.
    ② 메뉴를 따라가는 중(hop 이 1번 이상)에는 받은 JSON 에 문서 신호(문서 키워드 또는 .pdf)가 생길 때까지 계속.
       처음 연 시작 페이지가 바로 목록을 부르면 예전처럼 멈춘다(기존 사이트 회귀 방지).
    ③ 탐색은 문서 신호가 있는 마지막 응답부터 내려간다(없으면 예전처럼 마지막 응답).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"

MENU_CALL = {"path": "/menuList.do", "response": {"menus": [{"name": "공시실"}, {"name": "상품공시"}]}}
PRODUCT_CALL = {"path": "/product/list.do", "response": {"list": [{"prdNm": "건강보험", "fileNm": "terms_001.pdf"}]}}
CATEGORY_CALL = {"path": "/product/category.do", "response": {"list": [{"name": "보통약관"}]}}


def load_module():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("profile_autodiscover_fallback", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_menu_json_is_not_a_document_list():
    """재현: 메뉴 JSON(문서 키워드·.pdf 없음)은 문서 목록 신호가 아니다."""
    assert load_module().has_document_signal([MENU_CALL], "약관") is False


def test_pdf_file_in_json_is_a_document_signal():
    """응답에 .pdf 파일이 있으면 문서 목록 신호."""
    assert load_module().has_document_signal([MENU_CALL, PRODUCT_CALL], "약관") is True


def test_keyword_alone_is_not_a_signal():
    """'약관' 글자만으로는 신호가 아니다(메뉴·하단 링크에 '이용약관' 같은 글자가 흔해서 오판함).
    이 경우는 메뉴를 더 따라가고, 후보가 끝나면 마지막 응답부터 내려간다(기존 동작)."""
    assert load_module().has_document_signal([MENU_CALL, CATEGORY_CALL], "약관") is False


def test_list_call_prefers_last_call_with_signal():
    """메뉴 JSON 이 더 늦게 와도 문서 신호가 있는 응답부터 내려간다."""
    assert load_module().pick_list_call([PRODUCT_CALL, MENU_CALL], "약관") is PRODUCT_CALL


def test_list_call_without_signal_keeps_old_behavior():
    """신호가 하나도 없으면 예전처럼 마지막 응답."""
    other = {"path": "/x.do", "response": {"list": [{"a": 1}]}}
    assert load_module().pick_list_call([MENU_CALL, other], "약관") is other


@pytest.mark.parametrize("url, home", [
    ("https://www.example-insurer.test/mig-info.html", "https://www.example-insurer.test/"),
    ("https://www.example-insurer.test/a/b.do#!/x", "https://www.example-insurer.test/"),
    ("http://site.test:8080/p?q=1", "http://site.test:8080/"),
])
def test_site_home_is_scheme_and_host_only(url, home):
    """사이트 첫 화면 = 현재 주소의 scheme://호스트(포트)/ (경로·질의·# 제거)."""
    assert load_module().site_home(url) == home


@pytest.mark.parametrize("bad", [None, "", "javascript:void(0)", "/relative/path", 3])
def test_site_home_rejects_bad_input(bad):
    """잘못된 입력(절대 http(s) 주소 아님)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().site_home(bad)


@pytest.mark.parametrize("calls, keyword", [(None, "약관"), ("x", "약관"), ([MENU_CALL], ""), ([MENU_CALL], None)])
def test_signal_and_pick_reject_bad_input(calls, keyword):
    """잘못된 입력(목록 아님·키워드 비어 있음)은 ValueError."""
    module = load_module()
    with pytest.raises(ValueError):
        module.has_document_signal(calls, keyword)
    with pytest.raises(ValueError):
        module.pick_list_call(calls, keyword)


def test_pick_list_call_with_no_calls_is_error():
    """받은 응답이 하나도 없으면 고를 수 없다(ValueError)."""
    with pytest.raises(ValueError):
        load_module().pick_list_call([], "약관")
