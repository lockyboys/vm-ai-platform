"""증빙 규칙 반복 실행기 검증 (LuckyBoys 2026-11-21 "수정사항 로직화 + 고쳐질 때까지 반복", 옵션 자동 변경·최대 10회).

재현 대상: 11/18~11/21 메리츠 실패 오류 문장들(lists_found=0 / click_failures=2 / 바로가기 클릭 후 json=0).
브라우저 없이 가짜 runner 로 반복 흐름(성공·상한·규칙 없음·소스 수정 필요)을 확인한다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "harness/selffix/evidence_rule_loop.py"
SKIP = ["바로가기", "skip"]
# 11/21 01:11 실제 오류(시작 주소만 예시 호스트로 바꿈)
SKIP_CLICKED = ("ValueError: no '약관' PDF reached within 8 clicks; start=https://www.example-insurer.test/a.do; "
                "lists_found=2; best_scores=[0, 1]; clicked_lists=1; click_failures=0; click_errors=[]; "
                "click_notes=[대메뉴 바로가기:url=N,pop=0,req=0,json=0]; list_keys=body.a(x) | body.b(y); chain=['/rpc']")
NO_LISTS = "ValueError: no '약관' PDF reached within 8 clicks; lists_found=0; best_scores=[]; clicked_lists=0"
CLICK_FAILED = "ValueError: no '약관' PDF reached within 8 clicks; lists_found=2; best_scores=[1, 2]; clicked_lists=0; click_failures=2"
POPUP = ("ValueError: no '약관' PDF reached within 8 clicks; lists_found=1; best_scores=[3]; clicked_lists=1; "
         "click_notes=[상품A:url=N,pop=1,req=2,json=0]")


def load():
    """반복 실행기를 경로로 직접 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("evidence_rule_loop_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def settings():
    """테스트용 옵션(실제 config 값과 무관한 고정값)."""
    return {"start_link_max_hops": 5, "list_click_candidates": 3, "click_wait_ms": 10000}


def report_fail(error):
    """auto() 실패 보고서 흉내."""
    return {"result": "NEEDS_NEW_RULE", "attempts": [{"choice": 0, "error": error}]}


# --- 증빙 해석 ------------------------------------------------------------
def test_reproduce_parse_real_evidence():
    """재현: 11/21 오류 문장에서 클릭·건너뛰기 링크·JSON 수를 읽는다."""
    ev = load().parse_evidence(SKIP_CLICKED, SKIP)
    assert ev["lists_found"] == 2 and ev["clicked_lists"] == 1 and ev["click_failures"] == 0
    assert ev["best_score_max"] == 1 and ev["notes"] == 1 and ev["notes_skip"] == 1
    assert ev["notes_json"] == 0 and ev["notes_requests"] == 0 and ev["notes_popups"] == 0


def test_missing_fields_are_minus_one():
    """옛 형식 오류(값 없음)는 -1·0 으로 읽는다."""
    ev = load().parse_evidence("ValueError: something else", SKIP)
    assert ev["lists_found"] == -1 and ev["notes"] == 0 and ev["best_score_max"] == -1


@pytest.mark.parametrize("text, words", [(None, SKIP), ("", SKIP), ("x", None), ("x", [""])])
def test_parse_bad_input(text, words):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().parse_evidence(text, words)


# --- 규칙 고르기 ----------------------------------------------------------
def test_config_rules_cover_known_failures():
    """config 규칙표가 지금까지 본 유형을 모두 판정한다."""
    module = load()
    rules = module._LOOP["rules"]
    expect = {SKIP_CLICKED: "skip_link_clicked", NO_LISTS: "no_lists_more_hops",
              CLICK_FAILED: "click_failed_more_candidates", POPUP: "popup_opened"}
    for error, name in expect.items():
        rule, _ = module.pick_rule(module.parse_evidence(error, SKIP), settings(), rules)
        assert rule and rule["name"] == name, error


def test_set_rule_respects_max_and_falls_through():
    """옵션이 상한이면 그 규칙을 건너뛰고, 더 맞는 규칙이 없으면 (None, None)."""
    module = load()
    rules = [{"name": "hops", "when": [["lists_found", "==", 0]], "action": "set",
              "setting": "start_link_max_hops", "op": "add", "value": 3, "max": 7}]
    ev = module.parse_evidence(NO_LISTS, SKIP)
    assert module.pick_rule(ev, settings(), rules)[1] == 7          # 5+3 → 상한 7
    assert module.pick_rule(ev, {**settings(), "start_link_max_hops": 7}, rules) == (None, None)


def test_unknown_field_or_operator_raises():
    """규칙표 오타(모르는 필드·연산자)는 ValueError."""
    module = load()
    ev = module.parse_evidence(NO_LISTS, SKIP)
    with pytest.raises(ValueError):
        module.rule_matches({"when": [["nope", "==", 0]]}, ev)
    with pytest.raises(ValueError):
        module.rule_matches({"when": [["lists_found", "~", 0]]}, ev)


# --- 반복 흐름 ------------------------------------------------------------
def test_loop_changes_option_then_succeeds():
    """1회차 목록 없음 → 이동 한도 +3 → 2회차 성공."""
    module = load()
    seen = []

    def runner(current):
        seen.append(current["start_link_max_hops"])
        return report_fail(NO_LISTS) if len(seen) == 1 else {"result": "DISCOVERED_AND_VALID_SAVED"}

    loop = module.run_loop("x", runner, settings(), module._LOOP["rules"], SKIP, 10)
    assert loop["result"] == "SUCCESS" and seen == [5, 8]
    assert loop["rounds"][0]["change"] == {"start_link_max_hops": [5, 8]}


def test_loop_stops_for_source_change():
    """건너뛰기 링크만 클릭된 유형은 옵션으로 못 고치므로 제안과 함께 멈춘다."""
    module = load()
    loop = module.run_loop("x", lambda s: report_fail(SKIP_CLICKED), settings(), module._LOOP["rules"], SKIP, 10)
    assert loop["result"] == "NEEDS_SOURCE_CHANGE" and len(loop["rounds"]) == 1 and loop["proposal"]


def test_loop_max_rounds():
    """계속 같은 유형이면 상한에서 멈춘다(무한 반복 없음)."""
    module = load()
    rules = [{"name": "wait", "when": [["clicked_lists", ">=", 0]], "action": "set",
              "setting": "click_wait_ms", "op": "add", "value": 1, "max": 10**9}]
    loop = module.run_loop("x", lambda s: report_fail(CLICK_FAILED), settings(), rules, SKIP, 3)
    assert loop["result"] == "MAX_ROUNDS" and len(loop["rounds"]) == 3


def test_loop_no_rule_and_no_evidence():
    """맞는 규칙이 없거나 오류 증빙이 없으면 멈춘다."""
    module = load()
    assert module.run_loop("x", lambda s: report_fail("ValueError: other"), settings(), [], SKIP, 10)["result"] == "NO_RULE"
    assert module.run_loop("x", lambda s: {"result": "FAILED"}, settings(), [], SKIP, 10)["result"] == "NO_EVIDENCE"


@pytest.mark.parametrize("bad", [0, -1, True, "3"])
def test_loop_bad_max_rounds(bad):
    """잘못된 반복 상한은 ValueError."""
    module = load()
    with pytest.raises(ValueError):
        module.run_loop("x", lambda s: {}, settings(), [], SKIP, bad)


def test_config_max_rounds_is_user_choice():
    """사용자 결정: 최대 10회."""
    assert load()._LOOP["max_rounds"] == 10
