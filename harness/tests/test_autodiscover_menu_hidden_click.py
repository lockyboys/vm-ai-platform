"""메뉴 이동 보강 (LuckyBoys 2026-11-22 "이대로 진행 해!!", failhops_20261122T163534 근거).

증빙: '상품목록'·'상품공시' 메뉴 클릭이 3번 모두 TimeoutError(숨은 하위 메뉴),
      '공시실 펼치기/접기' 토글을 메뉴로 골라 이동 한도를 낭비 → 홈(main.do)으로 빠짐.
해결: (1) 클릭 실패 시 DOM click 이벤트(dispatch_event)로 한 번 더  (2) config 토글 글자 링크는 후보에서 뺀다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("explorer_menu_hidden", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_toggle_links_are_dropped():
    """재현: '공시실\\n펼치기'·'공시실\\n접기' 토글은 빼고 진짜 메뉴만 남긴다."""
    links = [{"text": "공시실\n펼치기"}, {"text": "상품목록"}, {"text": "공시실\n접기"}, {"text": "상품공시"}]
    assert [l["text"] for l in load().drop_toggle_links(links, ["펼치기", "접기"])] == ["상품목록", "상품공시"]


@pytest.mark.parametrize("args", [(None, ["접기"]), ([], None), ([], [""]), ([1], ["접기"])])
def test_drop_toggle_links_bad_input(args):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load().drop_toggle_links(*args)


def test_wiring_and_config():
    """메뉴 클릭 실패 시 dispatch_event 로 한 번 더, 토글 글자는 config 에만."""
    module = load()
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "page.dispatch_event(start_selector, \"click\")" in src
    # 17:06 재현: 이벤트 클릭 뒤 이동 대기가 없어 'Execution context was destroyed' → 대기 추가
    assert 'page.wait_for_timeout(int(_SETTINGS["click_wait_ms"]) // 5)' in src
    assert 'drop_toggle_links(page.evaluate(_LINKS_JS' in src
    assert module._SETTINGS["start_link_skip_keywords"] == ["펼치기", "접기"]
