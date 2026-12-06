"""한 주소로 모든 데이터를 주는 사이트(RPC 형태) 대응: 응답을 '주소 + 요청 내용'으로 구분하는 규칙 검증.

배경(LuckyBoys 2026-11-16, 실측 failure_20261116T012115_choice0.json)
    chain=['/json.smart', '/json.smart']; clicked_lists=1 — 분류·상품·문서 목록이 모두 같은 주소로 와서,
    주소만으로 '이미 누른 목록'·'여러 페이지 반복 데이터'를 판정하면 서로 다른 목록을 같은 것으로 본다.
규칙(사이트 비종속): call_key = 주소 + 요청 본문(키 정렬 JSON). 본문이 없으면 주소만(기존 사이트와 같음).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def load_module():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("profile_autodiscover_call_key", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rpc(body):
    """같은 주소, 다른 요청 본문을 가진 응답 1건."""
    return {"path": "/api.rpc", "body": body, "response": {"list": [1]}}


MENU = rpc({"service": "menu"})
PRODUCTS = rpc({"service": "productList", "category": "A"})


def test_reproduce_rpc_product_list_is_not_removed_as_common():
    """재현: 메뉴(같은 본문)는 여러 페이지 반복이라 빼고, 같은 주소의 상품 목록(다른 본문)은 남긴다.
    수정 전(주소만 비교)에는 상품 목록까지 빠져 빈 목록이 된다."""
    calls = [MENU, MENU, PRODUCTS]
    assert load_module().content_calls(calls, [0, 1]) == [PRODUCTS]


def test_call_key_differs_by_body_and_ignores_key_order():
    """본문이 다르면 키가 다르고, 키 순서만 다르면 같다."""
    module = load_module()
    assert module.call_key(MENU) != module.call_key(PRODUCTS)
    assert module.call_key(rpc({"a": 1, "b": 2})) == module.call_key(rpc({"b": 2, "a": 1}))


def test_call_key_without_body_is_path_only():
    """본문이 없거나 비면 주소만(기존 사이트 동작 유지)."""
    module = load_module()
    assert module.call_key({"path": "/list.do", "body": None}) == "/list.do"
    assert module.call_key({"path": "/list.do", "body": {}}) == "/list.do"
    assert module.call_key({"path": "/list.do"}) == "/list.do"


@pytest.mark.parametrize("bad", [None, "x", {"body": {}}, {"path": ""}, {"path": 3}])
def test_call_key_rejects_bad_input(bad):
    """잘못된 입력(dict 아님, 주소 없음·빈 값·문자열 아님)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().call_key(bad)
