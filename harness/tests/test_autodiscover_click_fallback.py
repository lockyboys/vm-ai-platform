"""목록 클릭 실패 시 다음 후보로 넘어가기 검증 (LuckyBoys 2026-11-18 "a안").

배경: 메리츠 11/18 21:05 실패 'TimeoutError: Page.click: Timeout 30000ms exceeded'.
  목록 항목과 가장 잘 맞은 화면 요소가 건너뛰기 링크(javascript:void(0))라 클릭이 안 됐고,
  예외가 그대로 올라가 탐색 전체가 멈췄다.
수정:
 - 점수>0 인 후보를 config.PROFILE_AUTODISCOVER["list_click_candidates"] 개까지 차례로 클릭(각 click_wait_ms 제한)
 - 모두 실패하면 다음 목록으로, 실패한 클릭 수는 실패 오류(click_failures)에 남긴다
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_click_fallback", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_click_failures_are_reported():
    """재현: 실패한 클릭 수가 오류에 남는다(수정 전에는 인자가 없어 TypeError)."""
    text = load().describe_list_stop("약관", START, [], ["/rpc"], 0,
                                     lists_found=1, best_scores=[3], click_failures=1)
    assert "click_failures=1" in text
    assert "lists_found=1" in text and "clicked_lists=0" in text


def test_click_failures_optional():
    """click_failures 를 안 주면 예전 문장(이전 테스트·서명 유지)."""
    text = load().describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=1, best_scores=[3])
    assert "click_failures" not in text


@pytest.mark.parametrize("bad", [-1, True, "1", 1.5])
def test_click_failures_bad_input(bad):
    """잘못된 click_failures 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[3], click_failures=bad)


def test_capture_run_tries_next_candidate():
    """capture_run 이 클릭 실패를 잡아 다음 후보로 넘어가고, 개수는 config 에서 읽는다."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert 'int(_SETTINGS["list_click_candidates"])' in src
    assert "timeout=_SETTINGS[\"click_wait_ms\"])" in src
    assert "click_failures += 1" in src
    assert "click_failures=click_failures" in src


def test_config_has_candidate_count():
    """후보 개수는 루트 config 에만 둔다(공통 지침 4번)."""
    sys.path.insert(0, str(ROOT))
    import config
    value = config.PROFILE_AUTODISCOVER["list_click_candidates"]
    assert isinstance(value, int) and value >= 1
