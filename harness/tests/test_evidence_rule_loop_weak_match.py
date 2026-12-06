"""②: 화면 일치 점수가 낮으면 후보 수 대신 메뉴 이동 한도 → 그래도 안 되면 제안과 함께 멈춤 (LuckyBoys 2026-11-21).

배경: 11/21 06:59 반복 실행기가 best_scores=[0, 1](클릭 후보 0개)인데 list_click_candidates 만 3→9로 올려 효과가 없었다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "harness/selffix/evidence_rule_loop.py"
SKIP = ["바로가기", "skip"]
WEAK = ("ValueError: no '약관' PDF reached within 8 clicks; lists_found=2; best_scores=[0, 1]; clicked_lists=0; "
        "click_failures=0; click_errors=[]; click_notes=[]")
STRONG = "ValueError: no '약관' PDF reached within 8 clicks; lists_found=2; best_scores=[0, 3]; clicked_lists=0; click_failures=0"


def load():
    """반복 실행기를 경로로 직접 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("evidence_rule_loop_weak", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings(hops=5):
    """테스트용 옵션."""
    return {"start_link_max_hops": hops, "list_click_candidates": 3, "click_wait_ms": 10000}


def test_reproduce_weak_match_raises_hops_not_candidates():
    """재현: 점수가 낮으면 클릭 후보가 아니라 메뉴 이동 한도를 늘린다(수정 전에는 후보 3→5)."""
    module = load()
    rule, value = module.pick_rule(module.parse_evidence(WEAK, SKIP), settings(), module._LOOP["rules"])
    assert rule["name"] == "weak_match_more_hops" and value == 8


def test_weak_match_stops_when_hops_at_max():
    """이동 한도가 상한이면 제안과 함께 멈춘다."""
    module = load()
    rule, value = module.pick_rule(module.parse_evidence(WEAK, SKIP), settings(14), module._LOOP["rules"])
    assert rule["name"] == "weak_match_stop" and value is None and rule["proposal"]


def test_strong_match_still_raises_candidates():
    """점수가 2점 이상이면 예전처럼 클릭 후보를 늘린다."""
    module = load()
    rule, value = module.pick_rule(module.parse_evidence(STRONG, SKIP), settings(), module._LOOP["rules"])
    assert rule["name"] == "low_match_more_candidates" and value == 5


def test_loop_weak_match_ends_with_proposal():
    """같은 약한 실패가 계속되면 한도를 올리다가 상한에서 NEEDS_SOURCE_CHANGE 로 멈춘다(무한 반복 없음)."""
    module = load()
    fail = {"result": "NEEDS_NEW_RULE", "attempts": [{"error": WEAK}]}
    loop = module.run_loop("x", lambda s: fail, settings(), module._LOOP["rules"], SKIP, 10)
    assert loop["result"] == "NEEDS_SOURCE_CHANGE"
    assert [r.get("rule") for r in loop["rounds"]][-1] == "weak_match_stop"
