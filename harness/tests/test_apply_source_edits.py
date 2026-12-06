"""재사용 수정·이동 도구 검증 (LuckyBoys 2026-11-22 1·2안). 임시 폴더에서만 동작한다."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

TOOL_PATH = Path(__file__).resolve().parents[2] / "FastAPI/LangGraph/apply_source_edits.py"


def load():
    """도구를 경로로 로드한다."""
    spec = importlib.util.spec_from_file_location("apply_source_edits_test", TOOL_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_edit_and_move_with_backup(tmp_path):
    """수정은 백업 뒤 반영, 이동은 지우지 않고 옮긴다."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "old.py").write_text("y = 2\n", encoding="utf-8")
    plan = {"backup_name": "t", "edits": [{"path": "a.py", "old": "x = 1", "new": "x = 2"}],
            "moves": [{"from": "old.py", "to_dir": "archive"}]}
    load().apply_plan(tmp_path, plan)
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    assert (tmp_path / "archive/old.py").is_file() and not (tmp_path / "old.py").exists()
    assert any((tmp_path / "harness/backups/t").iterdir())


def test_syntax_error_rolls_back(tmp_path):
    """문법 오류면 원복하고 이동하지 않는다."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "old.py").write_text("y = 2\n", encoding="utf-8")
    plan = {"backup_name": "t", "edits": [{"path": "a.py", "old": "x = 1", "new": "x = ("}],
            "moves": [{"from": "old.py", "to_dir": "archive"}]}
    with pytest.raises(ValueError):
        load().apply_plan(tmp_path, plan)
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 1\n" and (tmp_path / "old.py").exists()


@pytest.mark.parametrize("plan", [
    None, {}, {"backup_name": "t"},
    {"backup_name": "", "edits": [{"path": "a.py", "old": "x", "new": "y"}]},
    {"backup_name": "t", "edits": [{"path": "/etc/passwd", "old": "x", "new": "y"}]},
    {"backup_name": "t", "edits": [{"path": "../a.py", "old": "x", "new": "y"}]},
    {"backup_name": "t", "edits": [{"path": "a.py", "old": "", "new": "y"}]},
    {"backup_name": "t", "edits": [{"path": "a.py", "old": "zzz", "new": "y"}]},
    {"backup_name": "t", "moves": [{"from": "missing.py", "to_dir": "archive"}]},
])
def test_bad_plans_raise(tmp_path, plan):
    """잘못된 입력(형식·경로·0번/2번 일치·없는 파일) → ValueError, 파일은 그대로."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load().check_plan(tmp_path, plan)
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 1\n"
