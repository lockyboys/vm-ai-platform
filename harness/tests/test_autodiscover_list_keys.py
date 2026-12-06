"""목록 첫 항목 키 이름 증빙 검증 (LuckyBoys 2026-11-18 "①안으로 가는데 잘 되도록 해").

배경: 메리츠 11/18 21:25 'lists_found=2; best_scores=[1, 2]; click_failures=2'.
  찾은 목록이 상품 목록인지 메뉴인지 증빙만으로 알 수 없었다.
수정: 실패 오류에 목록마다 '경로(첫 항목 키…)'를 남긴다. 예) data.rows(prdNm,fileNm) | menus(name,url)
 - 목록 최대 3개, 키 최대 4개, 키 하나 최대 20자(오류 상한 380자 안에서 앞쪽에 둔다)
 - 값이 없으면 예전 문장 그대로, 잘못된 입력은 ValueError
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"
LONG_HOPS = [{"text": f"메뉴{i}", "action": "click"} for i in range(12)]


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_list_keys", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_list_keys_are_reported():
    """재현: 목록 경로와 첫 항목 키가 오류에 남는다(수정 전에는 인자가 없어 TypeError)."""
    module = load()
    text = module.describe_list_stop(
        "약관", START, LONG_HOPS, ["/rpc"], 0, lists_found=2, best_scores=[1, 2], click_failures=2,
        list_keys=[["menus", ["name", "url"]], ["data.rows", ["prdNm", "fileNm"]]])
    assert "list_keys=menus(name,url) | data.rows(prdNm,fileNm)" in text
    assert "click_failures=2" in text                       # 앞부분 증빙은 그대로 남는다
    assert len(text) <= module.MAX_LIST_STOP_CHARS


def test_list_keys_are_capped():
    """목록 3개·키 4개·키 20자까지만 적어 상한을 넘지 않는다."""
    module = load()
    many = [[f"list{i}", [f"key{j}_" + "x" * 30 for j in range(9)]] for i in range(6)]
    text = module.describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=6,
                                     best_scores=[0] * 6, list_keys=many)
    part = text.split("list_keys=")[1]
    assert "list3(" not in part                              # 4번째 목록부터 생략
    assert "key4_" not in part                               # 5번째 키부터 생략
    assert "x" * 21 not in part                              # 키 하나 20자 제한
    assert len(text) <= module.MAX_LIST_STOP_CHARS


def test_list_keys_optional():
    """list_keys 를 안 주면 예전 문장."""
    text = load().describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=1, best_scores=[1])
    assert "list_keys" not in text


@pytest.mark.parametrize("bad", [
    "menus",                       # 목록 아님
    [["menus"]],                   # 짝 아님
    [[1, ["a"]]],                  # 경로가 문자열 아님
    [["menus", "a"]],              # 키가 목록 아님
    [["menus", [1]]],              # 키가 문자열 아님
])
def test_list_keys_bad_input(bad):
    """잘못된 list_keys 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[1], list_keys=bad)


def test_list_keys_needs_lists_found():
    """list_keys 만 주고 lists_found 가 없으면 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, list_keys=[["menus", ["name"]]])


def test_capture_run_collects_list_keys():
    """capture_run 이 목록마다 첫 항목 키를 모아 실패 오류에 넘긴다."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert "last_list_keys.append([list_path, [str(k) for k in item.keys()]])" in src
    assert "list_keys=last_list_keys" in src
    assert "last_list_keys = []" in src
