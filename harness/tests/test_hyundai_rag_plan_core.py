"""hyundai_rag_plan_core 단위 테스트."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from crawler.multi.hyundai_rag_plan_core import (
    build_idempotent_rag_plan,
    build_sparse_mongo_audit,
)


def test_sparse_audit_modes() -> None:
    """insert/update/delete 모드별 sparse audit 키가 정확히 생성되는지 검증한다."""
    ins = build_sparse_mongo_audit(
        mode="insert",
        actor="LUCKYBOYS",
        now_iso="2026-12-19T00:00:00+00:00",
        program_id="PROG_1",
        client_ip="127.0.0.1",
    )
    assert set(ins.keys()) == {"created_by", "created_dt", "program_id", "client_ip"}

    upd = build_sparse_mongo_audit(mode="update", actor="OLLAMA", now_iso="2026-12-19T01:00:00+00:00")
    assert set(upd.keys()) == {"updated_by", "updated_dt"}

    dele = build_sparse_mongo_audit(mode="delete", actor="ADMIN", now_iso="2026-12-19T02:00:00+00:00")
    assert set(dele.keys()) == {"deleted_by", "deleted_dt"}

    with pytest.raises(ValueError):
        build_sparse_mongo_audit(mode="invalid", actor="X", now_iso="2026-12-19T00:00:00+00:00")


def test_duplicate_sha256_and_quarantine(tmp_path: Path) -> None:
    """동일 SHA-256 병합과 EMPTY_PDF_URL 격리를 검증한다."""
    terms_path = tmp_path / "terms.json"
    sample = {
        "records": [
            {"id": "1", "product_name": "상품A", "sha256": "a" * 64, "text": "약관 본문"},
            {"id": "2", "productName": "상품B", "sha256": "a" * 64, "text": "약관 본문"},
            {"id": "3", "product_name": "누락건", "error_code": "EMPTY_PDF_URL"},
        ]
    }
    terms_path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")

    plan = build_idempotent_rag_plan(
        terms_path,
        tmp_path,
        actor="LUCKYBOYS",
        now_iso="2026-12-19T00:00:00+00:00",
        program_id="HYUNDAI_RAG",
        client_ip="127.0.0.1",
    )
    assert plan["source_record_count"] == 3
    assert plan["quarantined_count"] == 1
    assert plan["unique_sha256_count"] == 1
    assert plan["duplicate_group_count"] == 1
    assert len(plan["documents"][0]["set"]["variants"]) == 2
