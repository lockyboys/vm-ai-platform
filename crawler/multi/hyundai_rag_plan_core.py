"""
현대해상 약관(output/hyundai) RAG 파이프라인용 sparse audit·SHA-256 중복 병합 유틸리티.
- MongoDB 감사 필드는 insert/update/delete 시점별 필수 키만 sparse하게 생성한다.
- 동일 SHA-256 레코드는 대표 문서 1건으로 병합하고 variants[]에 상품별 이력을 보존한다.
- EMPTY_PDF_URL 등 격리 대상은 upsert payload에서 제외한다.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def build_sparse_mongo_audit(
    *,
    mode: str,
    actor: str,
    now_iso: str,
    program_id: str | None = None,
    client_ip: str | None = None,
) -> dict[str, str]:
    """MongoDB 문서에 필요한 감사 필드만 sparse하게 생성한다."""
    audit: dict[str, str] = {}
    if mode == "insert":
        audit["created_by"] = actor
        audit["created_dt"] = now_iso
        if program_id:
            audit["program_id"] = program_id
        if client_ip:
            audit["client_ip"] = client_ip
    elif mode == "update":
        audit["updated_by"] = actor
        audit["updated_dt"] = now_iso
        if program_id:
            audit["program_id"] = program_id
        if client_ip:
            audit["client_ip"] = client_ip
    elif mode == "delete":
        audit["deleted_by"] = actor
        audit["deleted_dt"] = now_iso
    else:
        raise ValueError(f"지원하지 않는 감사 모드입니다: {mode}")
    return audit


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 180) -> list[str]:
    """약관 본문을 겹침 구간을 둔 RAG 청크로 분할한다."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return []
    chunks: list[str] = []
    step = max(1, chunk_size - overlap)
    for start in range(0, len(cleaned), step):
        part = cleaned[start : start + chunk_size]
        if part:
            chunks.append(part)
        if start + chunk_size >= len(cleaned):
            break
    return chunks


def build_idempotent_rag_plan(
    terms_json_path: Path,
    output_dir: Path,
    *,
    actor: str,
    now_iso: str,
    program_id: str,
    client_ip: str,
    embed_model: str = "nomic-embed-text",
    llm_model: str = "gemma4:12b-it-q4_K_M",
) -> dict[str, Any]:
    """196건 레코드를 SHA-256 기준으로 통합하고 sparse audit 기반 upsert 계획을 만든다."""
    raw_payload = json.loads(terms_json_path.read_text(encoding="utf-8"))
    records = raw_payload.get("records") if isinstance(raw_payload, dict) else raw_payload
    if not isinstance(records, list):
        raise ValueError("terms.json 형식이 올바르지 않습니다.")

    quarantined: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for item in records:
        if item.get("error_code") == "EMPTY_PDF_URL" or item.get("quarantined") is True:
            quarantined.append(item)
            continue
        sha = str(item.get("sha256") or "")
        if not sha:
            pdf_rel = item.get("pdf_path") or item.get("file_name") or ""
            pdf_path = (output_dir / pdf_rel).resolve()
            if pdf_path.exists():
                sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        grouped[sha].append(item)

    duplicate_groups: list[dict[str, Any]] = []
    documents: list[dict[str, Any]] = []
    insert_audit = build_sparse_mongo_audit(
        mode="insert", actor=actor, now_iso=now_iso, program_id=program_id, client_ip=client_ip
    )
    update_audit = build_sparse_mongo_audit(
        mode="update", actor=actor, now_iso=now_iso, program_id=program_id, client_ip=client_ip
    )

    for sha, members in sorted(grouped.items()):
        members_sorted = sorted(members, key=lambda r: str(r.get("id") or r.get("record_id") or ""))
        lead = members_sorted[0]
        if len(members_sorted) > 1:
            duplicate_groups.append(
                {
                    "sha256": sha,
                    "count": len(members_sorted),
                    "products": [m.get("product_name") or m.get("productName") for m in members_sorted],
                }
            )
        variants = [
            {
                "record_id": str(m.get("id") or m.get("record_id") or ""),
                "product_name": str(m.get("product_name") or m.get("productName") or ""),
                "pdf_path": str(m.get("pdf_path") or m.get("file_name") or ""),
            }
            for m in members_sorted
        ]
        chunks = chunk_text(str(lead.get("extracted_text") or lead.get("text") or ""))
        documents.append(
            {
                "upsert_filter": {"sha256": sha, "insurer_id": "HYUNDAI"},
                "set_on_insert": {
                    "mongodb_document_master_id": f"HYUNDAI_SHA256_{sha[:16]}",
                    "sha256": sha,
                    "insurer_id": "HYUNDAI",
                    "audit": insert_audit,
                },
                "set": {
                    "variants": variants,
                    "chunk_count": len(chunks),
                    "embed_model": embed_model,
                    "llm_model": llm_model,
                    "updated_audit": update_audit,
                },
            }
        )

    return {
        "source_record_count": len(records),
        "quarantined_count": len(quarantined),
        "unique_sha256_count": len(documents),
        "duplicate_group_count": len(duplicate_groups),
        "duplicate_groups": duplicate_groups,
        "documents": documents,
    }
