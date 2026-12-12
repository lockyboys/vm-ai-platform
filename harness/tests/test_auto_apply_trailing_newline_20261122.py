"""auto_apply.apply_with_rollback — 파일 끝 줄바꿈 보존 테스트 (2026-11-22, LuckyBoys 요청 4번).

[문제(재현 대상)]
  AI 제안 소스(proposed.py)는 파일 끝 줄바꿈('\\n')이 빠진 채 나오는 경우가 많다.
  apply_with_rollback은 제안 바이트를 그대로 원본에 써서(source.write_bytes(proposed.read_bytes())),
  원본이 줄바꿈으로 끝났어도 적용 후에는 'No newline at end of file'이 되었다
  (2026-11-22 자가수정 job c8ed8fcc·61886510에서 연속 발생, 사람이 매번 수동 복원).

[고친 뒤 계약]
  - 원본이 줄바꿈으로 끝나고 제안이 줄바꿈 없이 끝나면, 적용할 때 줄바꿈 1개를 붙인다.
  - 원본이 줄바꿈 없이 끝났으면 제안을 그대로 둔다(원본 형식을 따름, 새로 붙이지 않음).
  - 제안이 이미 줄바꿈으로 끝나면 그대로 둔다(중복으로 붙이지 않음).
  - 되돌림(rollback)은 예전처럼 원본 바이트 그대로 복원한다.
pytest·LLM은 실행하지 않는다(test_paths=[] → 문법 컴파일만).
"""
import hashlib

import pytest

from harness.mcp.tools import auto_apply


def _apply(tmp_path, original: bytes, proposal: bytes):
    """임시 원본·제안을 만들고 apply_with_rollback을 실행해 (결과 dict, 원본 경로)를 돌려준다."""
    source = tmp_path / "sample.py"
    source.write_bytes(original)
    proposed = tmp_path / "proposed.py"
    proposed.write_bytes(proposal)
    job_dir = tmp_path / "job"
    job_dir.mkdir()
    state = auto_apply.apply_with_rollback(
        source, proposed, job_dir, hashlib.sha256(original).hexdigest(),
        [], 600, tmp_path)
    return state, source


def test_trailing_newline_restored_when_proposal_drops_it(tmp_path):
    """재현: 원본 끝 줄바꿈 있음 + 제안 끝 줄바꿈 없음 → 적용 후에도 줄바꿈으로 끝나야 한다."""
    state, source = _apply(tmp_path, b"def keep():\n    return 1\n", b"def keep():\n    return 2")
    assert state["applied"] is True
    assert source.read_bytes() == b"def keep():\n    return 2\n"


def test_original_without_newline_stays_without(tmp_path):
    """원본 형식 존중: 원본이 줄바꿈 없이 끝났으면 새로 붙이지 않는다."""
    state, source = _apply(tmp_path, b"def keep():\n    return 1", b"def keep():\n    return 2")
    assert state["applied"] is True
    assert source.read_bytes() == b"def keep():\n    return 2"


def test_proposal_with_newline_not_duplicated(tmp_path):
    """중복 방지: 제안이 이미 줄바꿈으로 끝나면 하나 더 붙이지 않는다."""
    state, source = _apply(tmp_path, b"def keep():\n    return 1\n", b"def keep():\n    return 2\n")
    assert source.read_bytes() == b"def keep():\n    return 2\n"


def test_rollback_restores_original_bytes_exactly(tmp_path):
    """잘못된 입력(문법 오류 제안): 되돌림은 원본 바이트를 그대로 복원한다."""
    original = b"def keep():\n    return 1\n"
    state, source = _apply(tmp_path, original, b"def broken(:")
    assert state["rolled_back"] is True
    assert source.read_bytes() == original
