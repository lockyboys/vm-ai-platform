"""건너뛰기 링크를 클릭 후보에서 아예 빼기 검증 (LuckyBoys 2026-11-21 "건너뛰기 링크를 후보에서 아예 빼기 진행 해").

배경: 메리츠 11/21 01:11 'click_notes=[대메뉴 바로가기:url=N,pop=0,req=0,json=0]'.
  ②(click_rank)는 순서만 뒤로 미뤄, 점수>0 후보가 그 링크 하나뿐이면 그대로 클릭됐다.
수정: config.PROFILE_AUTODISCOVER["skip_link_keywords"] 글자가 든 요소는 후보 목록에서 제외(is_skip_link).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
SKIP = ["바로가기", "skip"]


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_skip_excluded", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_only_candidate_skip_link_is_excluded():
    """재현: 유일 후보가 '대메뉴 바로가기'면 후보가 0개가 된다(수정 전에는 함수가 없음)."""
    module = load()
    skip_link = {"index": 1, "text": "대메뉴 바로가기", "attrs": {"href": "javascript:void(0)"}}
    assert module.is_skip_link(skip_link, SKIP) is True
    assert [e for e in [skip_link] if not module.is_skip_link(e, SKIP)] == []


@pytest.mark.parametrize("text, expected", [
    ("Skip to content", True),          # 대소문자 무시
    ("건강보험 상품", False),
    ("", False),
])
def test_is_skip_link_cases(text, expected):
    """글자에 키워드가 있을 때만 건너뛰기 링크."""
    assert load().is_skip_link({"index": 1, "text": text, "attrs": {}}, SKIP) is expected


@pytest.mark.parametrize("element, keywords", [(None, SKIP), ({"text": "a"}, None), ({"text": "a"}, [""])])
def test_is_skip_link_bad_input(element, keywords):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().is_skip_link(element, keywords)


def test_capture_run_excludes_skip_links():
    """capture_run 후보 목록에서 건너뛰기 링크를 뺀다(정렬 규칙 ②는 그대로)."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert 'and not is_skip_link(e, _SETTINGS["skip_link_keywords"])' in src
    assert 'key=lambda e: click_rank(e, _SETTINGS["skip_link_keywords"])' in src
