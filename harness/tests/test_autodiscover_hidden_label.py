"""⑩-2 숨김 글자(접근성용 span) 라벨로 문서 버튼 찾기 (LuckyBoys 2026-11-22 16:09 failprobe 근거).

증빙: 버튼 = <a class="btn_file i_pdf" data-ng-click="pdfDown(sal,'file1',...)"><span>해당 상품 약관 PDF파일 다운로드</span></a>
 - 보이는 글자(innerText) 없음, 숨김 span 글자 17자 → 기존 라벨 상한 12자에 걸려 buttons=0.
해결: 보이는 글자가 없을 때 숨김 글자(textContent)를 라벨로 쓰고, 라벨 상한은 config(document_button_label_max_chars=30).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
RECORDS = [{"doc": 7, "text": "", "label": "해당 상품 약관 PDF파일 다운로드", "header": ""},
           {"doc": 8, "text": "", "label": "해당 상품 사업방법서 PDF파일 다운로드", "header": ""}]


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("explorer_hidden_label", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_long_hidden_label_found_with_label_limit():
    """재현: 라벨 17자는 상한 12로는 못 찾고(기존), 라벨 상한 30이면 약관 버튼만 찾는다."""
    module = load()
    assert module.doc_buttons(RECORDS, "약관", 12) == []
    assert [b["doc"] for b in module.doc_buttons(RECORDS, "약관", 12, 30)] == [7]


def test_header_match_allows_long_hidden_text():
    """⑩-3 재현(16:15 buttons=0): 숨김 안내문이 보이는 글자로 잡혀 17자여도 머리글 '약관' 칸이면 찾는다."""
    records = [{"doc": 9, "text": "해당 상품 약관 PDF파일 다운로드", "label": "", "header": "약관"},
               {"doc": 10, "text": "해당 상품 사업방법서 PDF파일 다운로드", "label": "", "header": "사업방법서"}]
    assert [b["doc"] for b in load().doc_buttons(records, "약관", 12, 30)] == [9]


@pytest.mark.parametrize("bad", [0, -1, True, "30"])
def test_label_limit_bad_input(bad):
    """라벨 상한이 양의 정수가 아니면 ValueError."""
    with pytest.raises(ValueError):
        load().doc_buttons(RECORDS, "약관", 12, bad)


def test_wiring_and_config():
    """JS 가 숨김 글자를 라벨에 넣고, 루프가 config 라벨 상한을 넘긴다."""
    module = load()
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "clean(el.innerText) ? '' : el.textContent" in src
    assert 'int(_SETTINGS["document_button_label_max_chars"])' in src
    assert module._SETTINGS["document_button_label_max_chars"] == 30
