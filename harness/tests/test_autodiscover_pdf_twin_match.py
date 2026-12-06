"""암호화 쌍둥이 값으로 다운로드 요청 일치 (LuckyBoys 2026-11-22 17:25 failprobe: buttons=5, matched=0 재현).

응답 항목: file1='/cu/car/111U.pdf', 'file1#[E]'='ENC+abc/=' — 다운로드 요청에는 암호화본이 실릴 수 있다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
RESPONSE = {"body": {"salPdList": [{"ttlNm": "상품A", "file1": "/cu/car/111U.pdf", "file1#[E]": "ENC+abc/=",
                                    "file2": "/cu/car/222U.pdf", "file2#[E]": "ENC2"}]}}


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("explorer_twin", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_encrypted_value_in_request_matches():
    """재현: 요청에 원래 경로 없이 암호화본만 있어도 file1 로 확정한다(수정 전 None)."""
    module = load()
    cands = module.pdf_fields_with_twins(RESPONSE)
    requests = [{"url": "https://x/hp/fileDownload.do?path=ENC%2Babc%2F%3D&fileNm=%EC%95%BD%EA%B4%80.pdf", "post_data": None}]
    assert module.match_pdf_request(requests, cands) == ("body.salPdList", "file1", "/cu/car/111U.pdf")


def test_twins_listed_and_old_shape_still_works():
    """쌍둥이 목록이 붙고, 3칸 후보도 예전처럼 동작한다."""
    module = load()
    assert module.pdf_fields_with_twins(RESPONSE)[0][3] == ["ENC+abc/="]
    old = [("body.salPdList", "file2", "/cu/car/222U.pdf")]
    assert module.match_pdf_request([{"url": "https://x/d?f=222U.pdf", "post_data": None}], old) == old[0]
    assert module.pdf_fields_with_twins(None) == []
