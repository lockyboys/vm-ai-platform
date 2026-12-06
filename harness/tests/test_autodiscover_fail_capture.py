"""⑤ 실패 캡처 보존 + 잘린 click_notes 해석 + 깊이 한도 규칙 검증 (LuckyBoys 2026-11-21 "⑤로 진행 해").

배경: 11/21 10:42 상품 목록 페이지에서 clicked_lists=8, 클릭마다 json=1 인데
  1) 오류 문장이 380자에서 잘려 'click_notes=[…' 닫는 괄호가 없어 반복 실행기가 클릭 기록을 0건으로 읽었고
  2) 실패 시 캡처 파일이 남지 않아 클릭 뒤 받은 JSON 을 볼 수 없었고
  3) 깊이 한도(max_depth)를 다 쓴 유형에 맞는 규칙이 없었다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOOP_PATH = ROOT / "harness/selffix/evidence_rule_loop.py"
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
SKIP = ["바로가기", "skip"]
TRUNCATED = ("ValueError: no '약관' PDF reached within 8 clicks; lists_found=1; best_scores=[1]; clicked_lists=8; "
             "click_failures=0; click_errors=[]; click_notes=[상품A:url=N,pop=0,req=1,json=1, 상품A:url=N,pop=0,req=1,js")


def load_loop():
    """반복 실행기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("evidence_rule_loop_fail", LOOP_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_truncated_click_notes_are_read():
    """재현: 잘린 click_notes 도 온전한 항목은 읽는다(수정 전에는 notes=0)."""
    ev = load_loop().parse_evidence(TRUNCATED, SKIP)
    assert ev["notes"] == 1 and ev["notes_json"] == 1 and ev["notes_requests"] == 1


def test_depth_exhausted_rule_raises_max_depth():
    """클릭할 때마다 JSON 이 오는데도 못 닿으면 깊이 한도를 늘린다."""
    module = load_loop()
    settings = {"max_depth": 8, "list_click_candidates": 3, "start_link_max_hops": 5, "click_wait_ms": 10000}
    rule, value = module.pick_rule(module.parse_evidence(TRUNCATED, SKIP), settings, module._LOOP["rules"])
    assert rule["name"] == "json_each_click_more_depth" and value == 12


def test_depth_rule_stops_at_max():
    """깊이 한도가 상한이면 제안과 함께 멈춘다."""
    module = load_loop()
    settings = {"max_depth": 16, "list_click_candidates": 3, "start_link_max_hops": 5, "click_wait_ms": 10000}
    rule, value = module.pick_rule(module.parse_evidence(TRUNCATED, SKIP), settings, module._LOOP["rules"])
    assert rule["name"] == "json_each_click_stop" and value is None and rule["proposal"]


def test_explorer_keeps_capture_on_failure():
    """탐색기는 실패해도 마지막 캡처를 failcapture_*.json 으로 남긴다."""
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert '_LAST_FAILED["calls"] = calls[:' in src
    assert 'f"failcapture_{stamp}_choice{choice}.json"' in src
