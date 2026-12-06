"""목록 단계 실패 증빙 보강 검증 (LuckyBoys 2026-11-18 "lists_found·best_score 를 남겨라").

배경: 메리츠 11/17 실패 'clicked_lists=0' 만으로는
  ㉠ 응답에서 목록을 하나도 못 찾았는지 / ㉡ 목록은 찾았지만 화면 요소와 맞는 게 없었는지(점수 0)
를 구분할 수 없었다. 오류 문장에 찾은 목록 수(lists_found)와 목록별 최고 점수(best_scores)를 넣는다.
 - 값이 없으면(None) 예전 문장 그대로(기존 테스트·실패 서명 유지)
 - 값이 있으면 잘리지 않도록 start 바로 뒤에 둔다(오류 상한 380자)
 - 잘못된 입력은 ValueError
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AUTODISCOVER = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"
# 실제 실패처럼 메뉴 이동이 길어 오류가 상한에 걸리는 경우
LONG_HOPS = [{"text": f"메뉴{i}", "action": "click"} for i in range(12)]


def load():
    """파일 경로로 탐색기 모듈을 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_list_scores", AUTODISCOVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_zero_clicks_cannot_tell_why():
    """재현: 값을 안 주면 예전처럼 lists_found·best_scores 가 없다(구분 불가 상태)."""
    text = load().describe_list_stop("약관", START, LONG_HOPS, ["/json.smart"], 0)
    # 예전 문장은 메뉴 이동이 길면 끝의 clicked_lists 마저 380자 상한에 잘린다(재현으로 확인).
    assert "clicked_lists=0" not in text
    assert "lists_found" not in text and "best_scores" not in text


def test_scores_survive_length_cap():
    """보강: 메뉴 이동이 길어도 lists_found·best_scores 는 잘리지 않는다."""
    module = load()
    text = module.describe_list_stop("약관", START, LONG_HOPS, ["/json.smart"], 0,
                                     lists_found=2, best_scores=[0, 0])
    assert text.startswith("no '약관' PDF reached within ")               # 서명 앞부분 유지
    assert "lists_found=2" in text and "best_scores=[0, 0]" in text
    assert "clicked_lists=0" in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


def test_no_lists_found_is_explicit():
    """㉠ 경우: 목록이 없으면 lists_found=0, best_scores=[] 로 보인다."""
    text = load().describe_list_stop("약관", START, [], ["/json.smart"], 0,
                                     lists_found=0, best_scores=[])
    assert "lists_found=0" in text and "best_scores=[]" in text


@pytest.mark.parametrize("lists_found, best_scores", [
    (-1, []),            # 음수
    (True, []),          # bool
    ("2", [0]),          # 문자열
    (1, "0"),            # 목록 아님
    (1, [True]),         # bool 점수
    (1, ["a"]),          # 숫자 아닌 점수
    (1, None),           # 한쪽만 줌
    (None, [0]),         # 한쪽만 줌
])
def test_invalid_inputs_raise(lists_found, best_scores):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0,
                                  lists_found=lists_found, best_scores=best_scores)


def test_capture_run_passes_scores():
    """capture_run 이 실패 오류에 두 값을 넘기고, 목록마다 최고 점수를 모은다."""
    src = AUTODISCOVER.read_text(encoding="utf-8")
    assert "lists_found=len(list(find_lists(chain[-1][\"response\"])))" in src
    assert "best_scores=last_scores" in src
    assert "last_scores.append(" in src
