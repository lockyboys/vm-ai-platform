"""시작 페이지가 목록을 부르지 않을 때 같은 사이트의 '공시실·상품목록' 메뉴로 옮겨 가는 규칙 검증 (사이트 비종속).

배경(LuckyBoys 2026-11-15 "A+B 처리", "소스를 그곳에 맞추지 말고 일반화")
    실측: 검색으로 고른 안내 페이지가 목록(JSON)을 부르지 않아 'start page made no JSON list request'.
    Playwright 로 본 실제 화면: 메뉴 링크가 진짜 주소(/xxx.do)인 것도 있고, href="#" 로 스크립트가
    여는 것(SPA 메뉴)도 있었다. 그래서 규칙은 '주소 이동'과 '클릭' 둘 다 지원해야 한다.
규칙(사이트 이름·URL·선택자 하드코딩 없음, 키워드는 config 에만)
    - 링크 글자에 config.PROFILE_AUTODISCOVER['start_link_keywords'] 키워드가 있으면 후보(앞 키워드일수록 우선)
    - 같은 호스트만. 진짜 주소면 'goto', 같은 페이지(#·javascript:)면 'click'
    - 이미 시도한 후보(start_link_key)는 다시 고르지 않는다(맴돌기 방지), 횟수는 config 상한
브라우저 없음: 고르는 규칙은 순수 함수(pick_start_link)로 시험한다.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
HOST = "www.example-insurer.test"
PAGE = f"https://{HOST}/notice.html"
KEYWORDS = ["상품목록", "상품공시", "공시실"]


def load_module():
    """탐색기를 경로로 직접 로드한다(Playwright 는 capture_run 안에서만 import 되므로 필요 없음)."""
    spec = importlib.util.spec_from_file_location("profile_autodiscover_hop", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def link(index, href, text):
    """화면에서 모은 링크 1개(브라우저 _LINKS_JS 가 돌려주는 모양과 같음)."""
    return {"index": index, "href": href, "text": text}


MENU = [
    link(0, f"https://{HOST}/main.do", "메인"),
    link(1, "https://m.blog.example.test/post", "상품목록 보러가기"),         # 다른 호스트 → 제외
    link(2, f"https://{HOST}/disclosure.do", "공시실"),                       # 진짜 주소 → goto
    link(3, f"{PAGE}#", "상품목록"),                                          # 같은 페이지 메뉴 → click
    link(4, "javascript:void(0)", "상품공시"),                                # 스크립트 메뉴 → click
]


def test_reproduce_spa_menu_link_is_clicked_not_navigated():
    """재현: 가장 앞 키워드(상품목록)가 href='#' 메뉴면 이동이 아니라 클릭으로 고른다."""
    picked = load_module().pick_start_link(MENU, KEYWORDS, HOST, PAGE, tried=[])
    assert picked["index"] == 3 and picked["action"] == "click"


def test_real_url_menu_is_navigated():
    """진짜 주소 링크는 goto 로 고른다(앞 후보를 이미 시도했을 때)."""
    module = load_module()
    tried = [module.start_link_key(MENU[3], PAGE), module.start_link_key(MENU[4], PAGE)]
    picked = module.pick_start_link(MENU, KEYWORDS, HOST, PAGE, tried)
    assert picked["index"] == 2 and picked["action"] == "goto" and picked["href"] == f"https://{HOST}/disclosure.do"


def test_no_matching_link_returns_none():
    """키워드가 있는 같은 호스트 링크가 없으면 None(추측 이동 없음)."""
    assert load_module().pick_start_link([link(0, f"https://{HOST}/a.do", "회사소개")], KEYWORDS, HOST, PAGE, []) is None


def test_all_candidates_tried_returns_none():
    """모든 후보를 시도했으면 None(같은 메뉴를 계속 누르지 않음)."""
    module = load_module()
    tried = [module.start_link_key(m, PAGE) for m in MENU]
    assert module.pick_start_link(MENU, KEYWORDS, HOST, PAGE, tried) is None


def test_config_has_keywords_and_hop_limit():
    """설정에 키워드 목록과 이동 상한이 있어야 한다(소스 하드코딩 금지)."""
    settings = load_module()._SETTINGS
    assert isinstance(settings["start_link_keywords"], list) and settings["start_link_keywords"]
    assert isinstance(settings["start_link_max_hops"], int) and 1 <= settings["start_link_max_hops"] <= 5


@pytest.mark.parametrize("links, keywords, host, page", [
    (None, KEYWORDS, HOST, PAGE), ("x", KEYWORDS, HOST, PAGE), (MENU, "상품목록", HOST, PAGE), (MENU, [], HOST, PAGE),
    (MENU, KEYWORDS, "", PAGE), (MENU, KEYWORDS, None, PAGE), (MENU, KEYWORDS, HOST, ""),
])
def test_bad_input_is_rejected(links, keywords, host, page):
    """잘못된 입력(목록 아님·키워드 비어 있음·호스트/현재 페이지 없음)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().pick_start_link(links, keywords, host, page, [])


def test_malformed_link_items_are_ignored():
    """모양이 잘못된 링크 항목(문자열·href 없음·index 없음)은 건너뛰고 나머지로 고른다."""
    items = ["bad", {"text": "상품목록"}, {"href": 3, "text": "상품목록", "index": 9},
             {"href": f"https://{HOST}/x.do", "text": "상품목록"}, MENU[2]]
    assert load_module().pick_start_link(items, KEYWORDS, HOST, PAGE, [])["index"] == 2
