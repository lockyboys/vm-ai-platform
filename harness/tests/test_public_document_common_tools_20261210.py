"""common/common_function.py 공개 문서 일반화 함수 및 sps_main_orchestrator 도구 회귀 테스트.

검증 의도:
- normalize_safe_identifier가 경로 이탈·공백·특수문자 입력을 차단하고 정상 슬러그를 정규화하는지 검증한다.
- list_public_document_sources가 config 정적 목록 없이 프로파일/출력 폴더를 동적 탐색하는지 검증한다.
- collect_public_documents / sync_public_documents_to_rag가 입력 검증 후 주입된 실행기에 위임하는지 검증한다.
- sps_main_orchestrator.py에 특정 기관명 하드코딩 없이 일반화 도구 3종이 등록되었는지 검증한다.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
from pathlib import Path

import pytest

from common.common_function import (
    collect_public_documents,
    list_public_document_sources,
    normalize_safe_identifier,
    sync_public_documents_to_rag,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Alpha_Source-1", "alpha_source-1"),
        ("  org01  ", "org01"),
    ],
)
def test_normalize_safe_identifier_accepts_valid_slugs(raw: str, expected: str):
    assert normalize_safe_identifier(raw, "source_key") == expected


@pytest.mark.parametrize("bad", ["", "   ", "../etc", "a/b", "a\\b", "-bad", "bad name", None, 123, "a" * 65])
def test_normalize_safe_identifier_rejects_unsafe_values(bad):
    with pytest.raises(ValueError):
        normalize_safe_identifier(bad, "source_key")


def test_list_public_document_sources_discovers_dynamically(tmp_path: Path):
    profile_dir = tmp_path / "profiles"
    output_dir = tmp_path / "output"
    profile_dir.mkdir()
    output_dir.mkdir()

    (profile_dir / "org_alpha.json").write_text("{}", encoding="utf-8")
    (profile_dir / "bad name.json").write_text("{}", encoding="utf-8")
    (profile_dir / "ignore.txt").write_text("x", encoding="utf-8")
    (output_dir / "org_beta").mkdir()
    (output_dir / "../escape_ignored" if False else output_dir / "bad dir").mkdir()

    found = list_public_document_sources(profile_dir=profile_dir, crawler_output_dir=output_dir)
    assert found == {"profiles": ["org_alpha"], "crawler_outputs": ["org_beta"]}


def test_collect_public_documents_validates_and_delegates():
    captured = {}

    def fake_crawler(**kwargs):
        captured.update(kwargs)
        return {kwargs["targets"]: {"total": 3, "downloaded": 3}}

    res = collect_public_documents(
        "Org_Alpha",
        limit=10,
        download=True,
        sale_status="selling",
        doc_types="all",
        crawler_fn=fake_crawler,
    )
    assert res["source_key"] == "org_alpha"
    assert captured == {
        "targets": "org_alpha",
        "limit": 10,
        "download": True,
        "sale_status": "selling",
        "doc_types": "all",
    }
    assert res["result"]["org_alpha"]["downloaded"] == 3

    with pytest.raises(ValueError):
        collect_public_documents("org_alpha", limit=-1, crawler_fn=fake_crawler)
    with pytest.raises(ValueError):
        collect_public_documents("org_alpha", limit=True, crawler_fn=fake_crawler)
    with pytest.raises(ValueError):
        collect_public_documents("org_alpha", sale_status="invalid", crawler_fn=fake_crawler)


def test_sync_public_documents_to_rag_validates_and_delegates(tmp_path: Path):
    captured = {}

    def fake_sync(**kwargs):
        captured.update(kwargs)
        return {"valid_count": 2, "dry_run": kwargs["dry_run"]}

    res = sync_public_documents_to_rag(
        "Org_Beta",
        collection="Public_Docs",
        dry_run=True,
        rebuild_index=False,
        source_dir=tmp_path / "src",
        rag_root=tmp_path / "rag",
        sync_fn=fake_sync,
    )
    assert res["source_key"] == "org_beta"
    assert res["collection"] == "public_docs"
    assert captured["insurer"] == "org_beta"
    assert captured["dry_run"] is True
    assert captured["rebuild_faiss"] is False
    assert captured["rag_root"] == tmp_path / "rag"
    assert res["result"]["valid_count"] == 2


def test_orchestrator_registers_generic_tools_without_hardcoded_org_names(monkeypatch):
    os.environ.setdefault("GOOGLE_API_KEY", "offline-test-placeholder")
    os.environ.setdefault("GEMINI_API_KEY", "offline-test-placeholder")
    root = Path(__file__).resolve().parents[2]
    orch_path = root / "FastAPI" / "LangGraph" / "sps_main_orchestrator.py"
    source_text = orch_path.read_text(encoding="utf-8")

    # 오케스트레이터 소스에 특정 보험사 하드코딩이 없어야 한다.
    for forbidden in ("hyundai", "현대해상", "meritz", "메리츠"):
        assert forbidden not in source_text.lower()

    spec = importlib.util.spec_from_file_location("sps_main_orchestrator_generic_test", orch_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert hasattr(mod, "list_available_document_sources")
    assert hasattr(mod, "collect_disclosure_documents")
    assert hasattr(mod, "sync_documents_to_rag")

    monkeypatch.setattr(
        "common.common_function.list_public_document_sources",
        lambda: {"profiles": ["sample_a"], "crawler_outputs": ["sample_b"]},
    )
    out = asyncio.run(mod.list_available_document_sources.ainvoke({}))
    assert out == {"profiles": ["sample_a"], "crawler_outputs": ["sample_b"]}

    captured_search = {}

    def fake_web_search(query: str, max_results: int = 5):
        captured_search["query"] = query
        captured_search["max_results"] = max_results
        return [{"title": "공시실", "url": "https://example.com/disclosure", "content": "약관"}]

    monkeypatch.setattr("common.common_function.web_search", fake_web_search)
    search_out = asyncio.run(
        mod.search_public_documents.ainvoke({"query": "  공개 문서 공시실  "})
    )
    assert "TavilySearchResults" not in source_text
    assert captured_search == {"query": "공개 문서 공시실", "max_results": 5}
    assert search_out == [{"title": "공시실", "url": "https://example.com/disclosure", "content": "약관"}]
