"""③ 파일 키 문서 신호 + ④ 목록 첫 항목 값 증빙 검증 (LuckyBoys 2026-11-21 "③과 ④를 함께 진행 해").

배경: 메리츠 11/21 09:40 4회차 'list_keys=body.list(ttlNm,ortxtFileNm,atcFilePthNm,atcFileDscCon)'.
  파일명·파일경로 키가 있는 목록을 찾았지만 값에 '.pdf' 가 없어 문서 목록으로 보지 않았다.
수정:
 ③ 키 이름이 config.PROFILE_AUTODISCOVER["document_file_key_keywords"] 와 맞고 값에 문서 키워드('약관')가 있으면
    문서 신호(has_document_signal)이자 문서 값(pick_document_value)으로 본다. '.pdf' 규칙은 그대로 우선.
 ④ 실패 오류에 목록마다 첫 항목 값 2개(list_samples, 80자)를 남긴다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
START = "https://www.example-insurer.test/disclosure.do"
FILE_LIST = {"body": {"list": [{"ttlNm": "건강보험 보통약관", "ortxtFileNm": "건강보험_보통약관_2026",
                                "atcFilePthNm": "/upload/a1b2", "atcFileDscCon": ""}]}}
NOTICE_LIST = {"body": {"list": [{"ttlNm": "공지", "ortxtFileNm": "안내문_2026", "atcFilePthNm": "/upload/zz"}]}}


def load():
    """탐색기를 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("pa_file_signal", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_file_key_list_is_document_signal():
    """재현: 파일 키 값에 '약관'이 있으면 '.pdf' 가 없어도 문서 신호(수정 전에는 False)."""
    module = load()
    assert module.has_document_signal([{"path": "/rpc", "response": FILE_LIST}], "약관") is True
    assert module.pick_document_value(FILE_LIST, "약관") == ("body.list", "ortxtFileNm", "건강보험_보통약관_2026")


def test_file_key_without_keyword_is_not_signal():
    """파일 키라도 값에 문서 키워드가 없으면(공지 첨부 등) 신호가 아니다."""
    module = load()
    assert module.has_document_signal([{"path": "/rpc", "response": NOTICE_LIST}], "약관") is False
    assert module.pick_document_value(NOTICE_LIST, "약관") is None


def test_pdf_rule_still_first():
    """'.pdf' 값이 있으면 예전처럼 그것을 고른다."""
    response = {"rows": [{"fileNm": "보통약관_파일", "pdfNm": "상해보험 약관.pdf"}]}
    assert load().pick_document_value(response, "약관") == ("rows", "pdfNm", "상해보험 약관.pdf")


def test_list_sample_text():
    """④: '경로:값1|값2' 80자 이내, 빈 값은 건너뜀."""
    sample = load().list_sample_text("body.list", FILE_LIST["body"]["list"][0])
    assert sample == "body.list:건강보험 보통약관|건강보험_보통약관_2026"


@pytest.mark.parametrize("path, item", [("", {}), (3, {}), ("p", None)])
def test_list_sample_text_bad_input(path, item):
    """잘못된 입력은 ValueError."""
    with pytest.raises(ValueError):
        load().list_sample_text(path, item)


def test_list_samples_in_message():
    """④: 실패 오류에 list_samples 가 최대 2개 남는다."""
    module = load()
    text = module.describe_list_stop("약관", START, [], ["/rpc"], 0, lists_found=3, best_scores=[1, 1, 1],
                                     list_samples=["a:1|2", "b:3|4", "c:5|6"])
    assert "list_samples=[a:1|2, b:3|4]" in text and "c:5|6" not in text
    assert len(text) <= module.MAX_LIST_STOP_CHARS


@pytest.mark.parametrize("bad", ["a", [1], [""]])
def test_list_samples_bad_input(bad):
    """잘못된 list_samples 는 ValueError."""
    with pytest.raises(ValueError):
        load().describe_list_stop("약관", START, [], [], 0, lists_found=1, best_scores=[1], list_samples=bad)


def test_wiring_and_config():
    """capture_run 연결과 config 키워드."""
    src = MODULE_PATH.read_text(encoding="utf-8")
    assert "last_list_samples.append(list_sample_text(list_path, item))" in src
    assert "list_samples=last_list_samples" in src
    sys.path.insert(0, str(ROOT))
    import config
    words = config.PROFILE_AUTODISCOVER["document_file_key_keywords"]
    assert isinstance(words, list) and words and all(isinstance(w, str) and w == w.lower() for w in words)
