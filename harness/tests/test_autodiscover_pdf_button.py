"""⑧ 파일명에 키워드가 없는 PDF 목록 → 화면의 '키워드 버튼'을 눌러 어느 필드인지 알아내기 (LuckyBoys 2026-11-22 "진행 해!!").

배경(11/22 02:43 failcapture): 메리츠 body.salPdList 28건에 file1~file3 = '/cu/car/…U.pdf' 가 있으나
파일명에 '약관' 글자가 없어 pick_document_value 가 못 찾고, 같은 상품만 16번 클릭하다 멈췄다.
해결: (1) 응답의 .pdf 값 후보를 모으고 (2) 화면에서 글자에 키워드가 든 짧은 버튼을 누른 뒤
      (3) 그 뒤 나간 요청에 어느 후보 값이 들었는지로 필드를 확정한다(사이트 이름·주소 하드코딩 없음).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
RESPONSE = {"body": {"salPdList": [
    {"ttlNm": "상품A", "file1": "/cu/car/111U.pdf", "file2": "/cu/car/222U.pdf", "file3": "/cu/car/333U.pdf"},
    {"ttlNm": "상품A", "file1": "/cu/car/444U.pdf", "file2": "", "file3": "/cu/car/666U.pdf"}]}}


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("profile_autodiscover_pdf_button", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_pdf_without_keyword_is_not_found():
    """재현: 파일명에 키워드가 없으면 기존 함수는 못 찾는다(그래서 버튼 탐색이 필요)."""
    assert load().pick_document_value(RESPONSE, "약관") is None


def test_pdf_fields_collects_pdf_values():
    """.pdf 로 끝나는 값만 (목록 경로, 필드, 값) 으로 모은다. 빈 값은 뺀다."""
    found = load().pdf_fields(RESPONSE)
    assert ("body.salPdList", "file3", "/cu/car/333U.pdf") in found
    assert all(v.endswith(".pdf") for _p, _f, v in found) and len(found) == 5


@pytest.mark.parametrize("bad", [None, [], "x"])
def test_pdf_fields_bad_input_is_empty(bad):
    """응답이 dict 가 아니면 빈 목록."""
    assert load().pdf_fields(bad) == []


def test_keyword_buttons_short_visible_first():
    """키워드가 든 짧은 글자 요소만, 보이는 것 먼저."""
    elements = [{"index": 1, "text": "보험약관", "hidden": True},
                {"index": 2, "text": "약관", "hidden": False},
                {"index": 3, "text": "이용약관 및 개인정보 처리방침 전체 보기", "hidden": False},
                {"index": 4, "text": "상품요약서", "hidden": False}]
    assert [e["index"] for e in load().keyword_buttons(elements, "약관", 12)] == [2, 1]


@pytest.mark.parametrize("args", [(None, "약관", 12), ([], "", 12), ([], "약관", 0), ([], "약관", True)])
def test_keyword_buttons_bad_input(args):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load().keyword_buttons(*args)


def test_match_pdf_request_by_value_or_basename():
    """버튼 클릭 뒤 요청 주소·본문에 후보 값(또는 파일 이름)이 들면 그 후보."""
    module = load()
    cands = module.pdf_fields(RESPONSE)
    requests = [{"url": "https://x/a.js", "post_data": None},
                {"url": "https://x/down?file=333U.pdf", "post_data": None}]
    assert module.match_pdf_request(requests, cands) == ("body.salPdList", "file3", "/cu/car/333U.pdf")
    assert module.match_pdf_request([{"url": "https://x/none", "post_data": "a=1"}], cands) is None


@pytest.mark.parametrize("args", [(None, []), ([], None), ([{"url": 1}], [("p", "f", "/a.pdf")])])
def test_match_pdf_request_bad_input(args):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load().match_pdf_request(*args)


def test_capture_run_wiring_and_config():
    """탐색 루프에 연결됐고 숫자 설정은 config 에만 있다."""
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "pre_target = None" in src and "target, elements = pre_target, []" in src
    settings = load()._SETTINGS
    assert settings["document_button_max_chars"] == 12 and settings["document_button_candidates"] == 3
