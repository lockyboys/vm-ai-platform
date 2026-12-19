"""
파일명: reset_reemit_with_audit.py
역할: ops 또는 all 스코프 검증 후 seen_quotes.db의 reemit_count를 안전하게 초기화하고
      WAL 포함 온라인 백업 및 JSONL 감사 로그를 남기는 운영 CLI.
주의: emit_count와 last_emitted_at은 보존하며, dev/db 스코프는 즉시 차단한다.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import time

# 덮어쓰기·초기화 작업은 ops/all 스코프만 허용한다.
ALLOWED_SCOPES = frozenset({"ops", "all"})


def reset_reemit_count(
    *,
    db_path: str,
    quote_id: str,
    scope: str,
    actor: str,
    reason: str,
    backup_dir: str = "/tmp/seen_quotes_backups",
    audit_log: str = "/data/vm_project/quote_reset_audit.jsonl",
) -> dict[str, object]:
    """
    지정한 quote_id의 reemit_count를 0으로 초기화한다.

    Args:
        db_path: 대상 SQLite DB 경로.
        quote_id: 초기화할 명언 식별자.
        scope: 호출자 스코프(ops, all만 허용).
        actor: 실행 주체 식별자.
        reason: 초기화 사유(감사 로그 기록용).
        backup_dir: 백업 스냅샷 저장 디렉터리.
        audit_log: JSONL 감사 로그 파일 경로.

    Returns:
        백업 경로, 변경 행 수, 전후 카운트를 담은 결과 딕셔너리.

    Raises:
        PermissionError: 허용되지 않은 스코프인 경우.
        FileNotFoundError: 대상 DB 파일이 없는 경우.
        LookupError: 대상 quote_id 행이 없는 경우.
    """
    normalized_scope = scope.strip().lower()
    if normalized_scope not in ALLOWED_SCOPES:
        # DB 접근 전 권한 경계에서 차단해 불필요한 락·백업을 막는다.
        raise PermissionError(f"Scope '{scope}' denied; allowed={sorted(ALLOWED_SCOPES)}")

    src_path = Path(db_path)
    if not src_path.exists():
        raise FileNotFoundError(f"Database not found: {src_path}")

    ts = int(time.time())
    backup_path = Path(backup_dir) / f"{src_path.stem}.bak.{ts}.db"
    backup_path.parent.mkdir(parents=True, exist_ok=True)

    # 파일 복사 대신 SQLite online backup API로 WAL 미반영 유실을 방지한다.
    with sqlite3.connect(str(src_path)) as src_conn, sqlite3.connect(str(backup_path)) as dst_conn:
        src_conn.backup(dst_conn)

    conn = sqlite3.connect(str(src_path), timeout=10.0)
    try:
        # 명시적 BEGIN IMMEDIATE로 동시 쓰기 경합을 직렬화한다.
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
        before = conn.execute(
            "SELECT emit_count, reemit_count, last_emitted_at FROM seen_quotes WHERE quote_id = ?",
            (quote_id,),
        ).fetchone()
        if before is None:
            conn.execute("ROLLBACK")
            raise LookupError(f"quote_id not found: {quote_id}")

        # reemit_count만 초기화해 과거 노출 이력과 쿨다운 기준을 유지한다.
        cur = conn.execute(
            "UPDATE seen_quotes SET reemit_count = 0 WHERE quote_id = ? AND reemit_count > 0",
            (quote_id,),
        )
        after = conn.execute(
            "SELECT emit_count, reemit_count, last_emitted_at FROM seen_quotes WHERE quote_id = ?",
            (quote_id,),
        ).fetchone()
        conn.execute("COMMIT")
    except Exception:
        # 예외 발생 시 부분 반영을 막기 위해 롤백을 시도한다.
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()

    record: dict[str, object] = {
        "ts": ts,
        "actor": actor,
        "scope": normalized_scope,
        "quote_id": quote_id,
        "reason": reason,
        "backup_path": str(backup_path),
        "updated_rows": cur.rowcount,
        "before": {"emit_count": before[0], "reemit_count": before[1], "last_emitted_at": before[2]},
        "after": {"emit_count": after[0], "reemit_count": after[1], "last_emitted_at": after[2]},
    }
    audit_path = Path(audit_log)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    # 감사 로그를 append 모드로 남겨 사후 추적성을 확보한다.
    with audit_path.open("a", encoding="utf-8") as fp:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def main() -> None:
    """CLI 인자를 파싱하고 reset_reemit_count를 실행한 뒤 결과를 JSON으로 출력한다."""
    parser = argparse.ArgumentParser(description="Safely reset reemit_count with backup and audit log.")
    parser.add_argument("--db", default="seen_quotes.db")
    parser.add_argument("--quote-id", required=True)
    parser.add_argument("--scope", required=True, choices=["dev", "db", "ops", "all"])
    parser.add_argument("--actor", default="ops_cli")
    parser.add_argument("--reason", required=True)
    args = parser.parse_args()

    result = reset_reemit_count(
        db_path=args.db,
        quote_id=args.quote_id,
        scope=args.scope,
        actor=args.actor,
        reason=args.reason,
    )
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
