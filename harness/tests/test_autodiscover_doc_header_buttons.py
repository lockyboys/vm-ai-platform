"""⑩ 표 머리글·title·alt 로 문서 버튼 찾기 (LuckyBoys 2026-11-22 "①~③을 바로 진행 해!!").

배경(11/22 14:05): pdf_probe=cands:84,buttons:0 — 화면에 '약관' 글자 버튼이 없음.
첨부 downloader/self_healer 는 '버튼이 든 표 칸의 머리글(th)에 약관' + title/img alt 로 찾았고,
다운로드 요청 본문 path= 에 응답의 .pdf 값이 들어간다(사이트 이름 없이 일반 규칙으로 반영).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("explorer_doc_header", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RECORDS = [
    {"doc": 0, "text": "Readycar개인용자동차보험", "label": "", "header": "상품명"},
    {"doc": 1, "text": "다운로드", "label": "", "header": "보험약관"},
    {"doc": 2, "text": "", "label": "약관 다운로드", "header": ""},
    {"doc": 3, "text": "약관", "label": "", "header": ""},
    {"doc": 4, "text": "다운로드", "label": "", "header": "상품요약서"},
    {"doc": 5, "text": "이용약관 및 개인정보 처리방침 전체", "label": "", "header": ""},
]


def test_reproduce_header_only_button_is_found():
    """재현: 글자에 키워드가 없어도 머리글에 있으면 찾는다(수정 전 함수 없음)."""
    found = load().doc_buttons(RECORDS, "약관", 12)
    assert [b["doc"] for b in found] == [3, 2, 1]
    assert found[-1]["selector"] == '[data-sps-doc="1"]'


@pytest.mark.parametrize("args", [(None, "약관", 12), ([], "", 12), ([], "약관", 0), ([], "약관", True),
                                  ([{"doc": "1", "text": "약관"}], "약관", 12)])
def test_doc_buttons_bad_input(args):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load().doc_buttons(*args)


def test_path_in_post_body_matches_candidate():
    """버튼 뒤 요청 본문 path=(인코딩)에 응답 .pdf 값이 있으면 그 후보로 확정한다."""
    module = load()
    cands = [("body.salPdList", "file1", "/cu/car/111U.pdf"), ("body.salPdList", "file3", "/cu/car/333U.pdf")]
    requests = [{"url": "https://x/hp/fileDownload.do", "post_data": "path=%2Fcu%2Fcar%2F333U.pdf&check=Y"}]
    assert module.match_pdf_request(requests, cands) == cands[1]


def test_wiring_and_config():
    """탐색 루프가 새 JS·함수·selector 를 쓰고 숫자 설정은 config 에만 있다."""
    module = load()
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "page.evaluate(_DOC_BUTTONS_JS" in src and "doc_buttons(probe_records" in src
    assert 'page.click(button["selector"]' in src and 'target.get("selector")' in src
    assert module._SETTINGS["document_button_scan_limit"] == 3000   # 14:19 seen=400 상한 도달 → 3000
    # ⑩-보강: AngularJS ng-click 요소 포함, 키워드 요소 증빙 저장
    assert "[ng-click]" in src and 'probe["kw_nodes"] = page.evaluate(_KEYWORD_NODES_JS, keyword)' in src
