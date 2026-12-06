"""다운로드 요청 확인에 쌍둥이 값 사용 (LuckyBoys 2026-11-22 17:54 재현).

17:54: 버튼으로 file 을 확정한 뒤 다운로드 클릭 → POST 본문 path=<암호화본>&id=... 이라
'download request with the file name' 확인에서 실패. 쌍둥이 값도 확인에 쓰도록 연결됐는지 검사한다.
"""
from __future__ import annotations

from pathlib import Path

EXPLORER_PATH = Path(__file__).resolve().parents[2] / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def test_wiring_uses_twins_for_download_check():
    """쌍둥이 값이 확정 단계에서 저장되고, 다운로드 요청 확인(주소·본문)에 쓰인다."""
    src = EXPLORER_PATH.read_text(encoding="utf-8")
    assert "pre_twins = next((list(c[3]) for c in pdf_candidates" in src
    assert 'quoted |= {urllib.parse.quote(t, safe="") for t in pre_twins if t}' in src
    assert "or _text(v) in pre_twins" in src
    # 18:05 재현: 요청에 쌍둥이만 실리면 문서 값을 쌍둥이 필드·값으로 바꾼다
    assert "found = (found[0], twin_field, hit_twin)" in src
