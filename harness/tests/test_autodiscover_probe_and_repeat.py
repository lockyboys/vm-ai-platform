"""⑨ 버튼 탐색 증빙 + 같은 항목 반복 클릭 방지 (LuckyBoys 2026-11-22 "⑨ 두 가지를 함께 고쳐!!").

배경(11/22 08:11): ⑧ 적용 뒤에도 같은 결과(Readycar개인용자 16번 클릭). 버튼을 찾았는지·눌렀는지 증빙이 없어 원인 미확인.
 1) 버튼 탐색 결과(후보 .pdf 수, 찾은 버튼 수, 일치 여부)를 오류 문장 앞쪽에 짧게, 상세는 failprobe_*.json 에 남긴다.
 2) 한 번 클릭한 글자의 요소는 다시 후보로 쓰지 않는다.
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
LOOP_PATH = ROOT / "harness/selffix/evidence_rule_loop.py"


def load(path: Path, name: str):
    """모듈을 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_probe_summary_uses_last_probe():
    """재현: 마지막 탐색 결과를 짧은 증빙으로 만든다(수정 전에는 함수 없음)."""
    explorer = load(EXPLORER_PATH, "explorer_probe")
    probe = [{"cands": 3, "buttons": [], "clicks": []},
             {"cands": 84, "buttons": ["약관", "보험약관"], "clicks": [{"text": "약관", "reqs": []}], "matched": False}]
    assert explorer.probe_summary(probe) == "pdf_probe=cands:84,buttons:2,matched:0; "
    assert explorer.probe_summary([]) == "pdf_probe=none; "


@pytest.mark.parametrize("bad", [None, "x", [1], [{"cands": "3", "buttons": []}], [{"cands": 1, "buttons": "a"}]])
def test_probe_summary_bad_input(bad):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load(EXPLORER_PATH, "explorer_probe_bad").probe_summary(bad)


def test_loop_still_reads_evidence_with_probe():
    """오류 문장 앞에 pdf_probe 가 들어가도 반복 실행기는 기존 증빙을 그대로 읽는다."""
    loop = load(LOOP_PATH, "loop_probe")
    text = ("ValueError: no '약관' PDF reached within 8 clicks; pdf_probe=cands:84,buttons:0,matched:0; "
            "start=https://a/b; lists_found=1; best_scores=[1]; clicked_lists=2; click_failures=0; "
            "click_errors=[]; click_notes=[상품A:url=N,pop=0,req=1,json=1]; chain=[]; hops=[]")
    ev = loop.parse_evidence(text, ["skip"])
    assert ev["clicked_lists"] == 2 and ev["notes_json"] == 1 and ev["best_score_max"] == 1


def test_wiring_probe_file_and_no_repeat():
    """탐색 루프에 증빙·failprobe 저장·같은 글자 재클릭 방지가 연결됐다."""
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "probe_summary(_LAST_FAILED.get(\"pdf_probe\", []))" in src
    assert "failprobe_" in src
    assert "_text(e.get(\"text\")) not in clicked_texts" in src
    assert "clicked_texts.add(" in src
