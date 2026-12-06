"""목록 시작 응답 선택 보강 검증 (LuckyBoys 2026-11-18 "1안 실행").

배경: 메리츠 11/18 실패 'lists_found=0; chain=['/json.smart']'.
  한 주소(RPC)로 여러 응답이 오는 사이트에서 문서 신호(.pdf)가 없으면 '마지막 응답'을 골랐는데,
  그 응답에 목록이 하나도 없어(코드값·건수 등) 목록 클릭이 0번이었다.
수정: 문서 신호가 없으면 '목록(객체들의 배열)이 들어 있는 마지막 응답'을 고르고, 그것도 없으면 예전처럼 마지막 응답.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"

# 같은 주소, 다른 요청 본문(RPC 형태). 상품 목록 뒤에 목록 없는 응답(건수·코드값)이 온다.
LIST_CALL = {"path": "/rpc", "body": {"id": "A"}, "response": {"data": {"rows": [{"name": "상품1"}, {"name": "상품2"}]}}}
NO_LIST_CALL = {"path": "/rpc", "body": {"id": "B"}, "response": {"total": 2, "code": "00"}}
PDF_CALL = {"path": "/rpc", "body": {"id": "C"}, "response": {"rows": [{"file": "doc_1.pdf"}]}}


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_pick_lists", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_last_call_without_list_is_not_picked():
    """재현: 목록 없는 응답이 마지막에 와도 목록이 있는 응답부터 내려간다(수정 전에는 NO_LIST_CALL)."""
    assert load().pick_list_call([LIST_CALL, NO_LIST_CALL], "약관") is LIST_CALL


def test_document_signal_still_wins():
    """문서 신호(.pdf)가 있으면 예전처럼 그 응답이 우선."""
    assert load().pick_list_call([PDF_CALL, LIST_CALL, NO_LIST_CALL], "약관") is PDF_CALL


def test_no_lists_anywhere_keeps_last_call():
    """목록이 하나도 없으면 예전처럼 마지막 응답."""
    other = {"path": "/rpc", "response": {"ok": True}}
    assert load().pick_list_call([NO_LIST_CALL, other], "약관") is other


def test_non_dict_items_and_responses_are_skipped():
    """dict 가 아닌 항목·응답이 섞여도 오류 없이 목록 있는 응답을 고른다."""
    weird = {"path": "/rpc", "response": [1, 2, 3]}
    assert load().pick_list_call([LIST_CALL, "x", weird, NO_LIST_CALL], "약관") is LIST_CALL


@pytest.mark.parametrize("calls, keyword", [(None, "약관"), ([LIST_CALL], ""), ([], "약관"), ("x", "약관")])
def test_bad_input_raises(calls, keyword):
    """잘못된 입력·빈 목록은 ValueError(기존 규칙 유지)."""
    with pytest.raises(ValueError):
        load().pick_list_call(calls, keyword)
