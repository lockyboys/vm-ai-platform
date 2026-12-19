"""
파일명: test_reset_reemit_with_audit.py
역할: reset_reemit_with_audit.py의 권한 차단(dev), WAL 포함 온라인 백업 생성,
      reemit_count 조건부 초기화, JSONL 감사 로그 기록을 검증하는 pytest 스위트.
의존성: pytest, sqlite3, json, pathlib, reset_reemit_with_audit.reset_reemit_count
"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import sys

import pytest

# 테스트 실행 위치와 무관하게 대상 모듈을 임포트할 수 있도록 루트를 추가한다.
REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from reset_reemit_with_audit import reset_reemit_count


def _create_seen_quotes_db(db_path: Path) -> None:
    """테스트용 seen_quotes SQLite DB와 초기 레코드를 생성한다."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            """
            CREATE TABLE seen_quotes (
                quote_id TEXT PRIMARY KEY,
                emit_count INTEGER NOT NULL DEFAULT 0,
                reemit_count INTEGER NOT NULL DEFAULT 0,
                last_emitted_at INTEGER
            )
            """
        )
        conn.execute(
            """
            INSERT INTO seen_quotes (quote_id, emit_count, reemit_count, last_emitted_at)
            VALUES (?, ?, ?, ?)
            """,
            ("q_consistency_02", 2, 1, 1734500000),
        )
        conn.commit()
    finally:
        conn.close()


def _fetch_row(db_path: Path, quote_id: str) -> tuple[int, int, int | None]:
    """지정한 quote_id의 카운트 및 마지막 노출 시각을 조회한다."""
    conn = sqlite3.connect(str(db_path))
    try:
        row = conn.execute(
            "SELECT emit_count, reemit_count, last_emitted_at FROM seen_quotes WHERE quote_id = ?",
            (quote_id,),
        ).fetchone()
        assert row is not None, f"Row not found: {quote_id}"
        return row
    finally:
        conn.close()


def test_dev_scope_blocked_before_mutation(tmp_path: Path) -> None:
    """dev 스코프는 DB 접근 전 차단되며 백업 및 감사 로그를 남기지 않는지 검증한다."""
    db_path = tmp_path / "seen_quotes.db"
    backup_dir = tmp_path / "backups"
    audit_log = tmp_path / "quote_reset_audit.jsonl"
    _create_seen_quotes_db(db_path)

    with pytest.raises(PermissionError):
        reset_reemit_count(
            db_path=str(db_path),
            quote_id="q_consistency_02",
            scope="dev",
            actor="dev_tester",
            reason="unauthorized reset attempt",
            backup_dir=str(backup_dir),
            audit_log=str(audit_log),
        )

    # 차단 후 원본 값 유지 및 부작용(백업·감사 파일) 미생성을 확인한다.
    assert _fetch_row(db_path, "q_consistency_02") == (2, 1, 1734500000)
    assert not backup_dir.exists()
    assert not audit_log.exists()


def test_ops_reset_creates_backup_and_audit_log(tmp_path: Path) -> None:
    """ops 스코프 초기화 시 백업 보존, reemit_count 초기화, 감사 로그 적재를 검증한다."""
    db_path = tmp_path / "seen_quotes.db"
    backup_dir = tmp_path / "backups"
    audit_log = tmp_path / "quote_reset_audit.jsonl"
    _create_seen_quotes_db(db_path)

    result = reset_reemit_count(
        db_path=str(db_path),
        quote_id="q_consistency_02",
        scope="ops",
        actor="ops_cli",
        reason="manual re-approval after cap test",
        backup_dir=str(backup_dir),
        audit_log=str(audit_log),
    )

    # emit_count와 last_emitted_at은 보존되고 reemit_count만 0이 되어야 한다.
    assert result["updated_rows"] == 1
    assert _fetch_row(db_path, "q_consistency_02") == (2, 0, 1734500000)

    # 백업 스냅샷 파일이 생성되었고 초기화 이전 값(reemit_count=1)을 담고 있는지 확인한다.
    backup_path = Path(str(result["backup_path"]))
    assert backup_path.exists()
    assert _fetch_row(backup_path, "q_consistency_02") == (2, 1, 1734500000)

    # JSONL 감사 로그에 전후 상태와 사유가 정확히 기록되었는지 검증한다.
    lines = audit_log.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["scope"] == "ops"
    assert entry["quote_id"] == "q_consistency_02"
    assert entry["reason"] == "manual re-approval after cap test"
    assert entry["backup_path"] == str(backup_path)
    assert entry["before"]["reemit_count"] == 1
    assert entry["after"]["reemit_count"] == 0


def test_all_scope_idempotent_when_already_zero(tmp_path: Path) -> None:
    """all 스코프에서 이미 reemit_count가 0인 행은 멱등하게 처리되는지 검증한다."""
    db_path = tmp_path / "seen_quotes.db"
    backup_dir = tmp_path / "backups"
    audit_log = tmp_path / "quote_reset_audit.jsonl"
    _create_seen_quotes_db(db_path)

    first = reset_reemit_count(
        db_path=str(db_path),
        quote_id="q_consistency_02",
        scope="all",
        actor="admin_cli",
        reason="first reset",
        backup_dir=str(backup_dir),
        audit_log=str(audit_log),
    )
    second = reset_reemit_count(
        db_path=str(db_path),
        quote_id="q_consistency_02",
        scope="all",
        actor="admin_cli",
        reason="second reset check",
        backup_dir=str(backup_dir),
        audit_log=str(audit_log),
    )

    assert first["updated_rows"] == 1
    assert second["updated_rows"] == 0
    assert len(audit_log.read_text(encoding="utf-8").splitlines()) == 2
