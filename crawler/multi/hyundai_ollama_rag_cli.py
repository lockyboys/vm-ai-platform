"""
hyundai_rag_plan_core 기반 Ollama RAG LLM CLI 래퍼.
- /api/embed로 고유 SHA-256 청크 임베딩을 생성한다.
- /api/generate로 중복 병합 문서의 검색 키워드·주의사항을 검증한다.
- MongoDB upsert 페이로드는 set_on_insert / set 구조로 직렬화한다.
"""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from crawler.multi.hyundai_rag_plan_core import build_idempotent_rag_plan


def embed_chunks(base_url: str, model: str, texts: list[str], timeout_sec: int = 180) -> list[list[float]]:
    """Ollama /api/embed 호출."""
    if not texts:
        return []
    resp = requests.post(
        f"{base_url.rstrip('/')}/api/embed",
        json={"model": model, "input": texts},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    payload = resp.json()
    vectors = payload.get("embeddings")
    if not isinstance(vectors, list):
        raise ValueError("Ollama /api/embed 응답에 embeddings가 없습니다.")
    return vectors


def verify_document(base_url: str, model: str, sha256: str, variants: list[dict[str, Any]], timeout_sec: int = 180) -> str:
    """Ollama /api/generate 호출."""
    names = [v.get("product_name", "") for v in variants]
    prompt = (
        f"보험 약관 RAG 검증: sha256={sha256[:16]}, variants={names}. "
        "검색 키워드 3개와 중복 병합 주의사항 1줄을 한국어로 출력하라."
    )
    resp = requests.post(
        f"{base_url.rstrip('/')}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    return str(resp.json().get("response") or "").strip()


def main() -> None:
    """CLI 진입점."""
    parser = argparse.ArgumentParser(description="Hyundai Ollama RAG CLI")
    parser.add_argument("--terms-json", type=Path, default=Path("output/hyundai/terms.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("output/hyundai"))
    parser.add_argument("--out", type=Path, default=Path("output/hyundai/ollama_rag_plan.json"))
    parser.add_argument("--ollama-host", default=os.environ.get("OLLAMA_HOST", "http://localhost:11434"))
    parser.add_argument("--embed-model", default=os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text"))
    parser.add_argument("--llm-model", default=os.environ.get("OLLAMA_MODEL", "gemma4:12b-it-q4_K_M"))
    parser.add_argument("--dry-run-no-ollama", action="store_true")
    args = parser.parse_args()

    now_iso = datetime.now(timezone.utc).isoformat()
    plan = build_idempotent_rag_plan(
        args.terms_json,
        args.output_dir,
        actor="LUCKYBOYS",
        now_iso=now_iso,
        program_id="HYUNDAI_OLLAMA_RAG_CLI_20261219",
        client_ip="127.0.0.1",
        embed_model=args.embed_model,
        llm_model=args.llm_model,
    )

    if not args.dry_run_no_ollama:
        for doc in plan["documents"]:
            sha = doc["set_on_insert"]["sha256"]
            variants = doc["set"]["variants"]
            doc["set"]["ollama_verification"] = verify_document(args.ollama_host, args.llm_model, sha, variants)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
