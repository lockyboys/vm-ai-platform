"""
목적: 현대해상 공시실 수집 어댑터(판매 중·판매 중지 포함) 및 RAG 동기화 기능 검증 테스트.
주의: 외부 네트워크/브라우저를 띄우지 않고 임시 디렉터리와 입력 검증으로 안전하게 검증한다.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from crawler.multi import run_insurer_crawler as module
from FastAPI.LangGraph import langgraph_long_term_memory_agent as rag_agent
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings


class _FakeOllamaEmbeddings(Embeddings):
    """외부 Ollama 데몬 없이 결정적 8차원 벡터를 생성하는 테스트용 임베딩."""

    model = "bge-m3"

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        base = [float((sum(ord(ch) for ch in text) + idx * 17) % 97) / 97.0 for idx in range(8)]
        return base


def test_run_crawler_rejects_invalid_sale_status():
    """잘못된 sale_status 입력은 크롤러 프로세스를 띄우기 전에 ValueError로 거부해야 한다."""
    with pytest.raises(ValueError, match="sale_status"):
        module.run_crawler(targets="hyundai", limit=1, download=False, sale_status="invalid_mode")
    with pytest.raises(ValueError, match="doc_types"):
        module.run_crawler(targets="hyundai", limit=1, download=False, doc_types="unknown_docs")


def test_sync_terms_to_rag_rejects_empty_insurer_and_missing_dir(tmp_path: Path):
    """빈 보험사 ID와 존재하지 않는 수집 폴더는 각각 ValueError/FileNotFoundError로 거부해야 한다."""
    with pytest.raises(ValueError, match="insurer"):
        module.sync_terms_to_rag(insurer="", dry_run=True, source_dir=tmp_path)

    with pytest.raises(FileNotFoundError):
        module.sync_terms_to_rag(insurer="hyundai", dry_run=True, source_dir=tmp_path / "missing")

    empty_src = tmp_path / "empty_hyundai"
    (empty_src / "pdfs").mkdir(parents=True)
    empty_rag = tmp_path / "empty_rag" / "hyundai"
    empty_res = module.sync_terms_to_rag(insurer="hyundai", dry_run=False, source_dir=empty_src, rag_root=empty_rag)
    assert empty_res["valid_count"] == 0
    assert (empty_rag / "rag_sync_manifest.json").is_file()


def test_sync_terms_to_rag_dry_run_and_apply_preserves_originals(tmp_path: Path):
    """유효한 판매중·판매중지 PDF만 선별 복사하고, 손상 PDF는 스킵하며 원본을 보존한다."""
    src_dir = tmp_path / "src" / "hyundai"
    pdf_dir = src_dir / "pdfs"
    pdf_dir.mkdir(parents=True)
    rag_dir = tmp_path / "rag" / "hyundai"

    selling_pdf = pdf_dir / "selling__Hicar__20261025_현재__약관.pdf"
    manual_pdf = pdf_dir / "selling__Hicar__20261025_현재__상품설명서.pdf"
    discontinued_pdf = pdf_dir / "discontinued__Hicar__20240411_20240531__약관.pdf"
    broken_pdf = pdf_dir / "broken__fake.pdf"

    valid_bytes = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"
    selling_pdf.write_bytes(valid_bytes)
    manual_pdf.write_bytes(valid_bytes)
    discontinued_pdf.write_bytes(valid_bytes)
    broken_pdf.write_bytes(b"<html>blocked</html>")

    org_dry = module.organize_output_pdfs_into_folders(insurer="hyundai", dry_run=True, source_dir=src_dir)
    assert org_dry["moved_count"] == 3
    assert selling_pdf.is_file()

    # 1) dry-run 검증: 복사본/매니페스트를 만들지 않고 유효 2건, 스킵 1건만 보고
    dry = module.sync_terms_to_rag(insurer="hyundai", dry_run=True, source_dir=src_dir, rag_root=rag_dir)
    assert dry["dry_run"] is True
    assert dry["valid_count"] == 3
    assert dry["product_group_count"] == 1
    assert dry["doc_type_counts"] == {"약관": 2, "상품설명서": 1}
    assert dry["sale_status_counts"] == {"selling": 2, "discontinued": 1}
    assert len(dry["skipped"]) == 1
    assert dry["copied"] == []
    assert not rag_dir.exists()

    # 2) 실제 동기화: selling/discontinued x 5종 문서유형 하위 폴더로 분리 복사 및 원본 보존 확인
    applied = module.sync_terms_to_rag(insurer="hyundai", dry_run=False, source_dir=src_dir, rag_root=rag_dir)
    assert applied["dry_run"] is False
    assert applied["valid_count"] == 3
    assert len(applied["copied"]) == 3
    assert (rag_dir / "selling" / "약관" / selling_pdf.name).is_file()
    assert (rag_dir / "selling" / "상품설명서" / manual_pdf.name).is_file()
    assert (rag_dir / "discontinued" / "약관" / discontinued_pdf.name).is_file()
    for s_dir in ("selling", "discontinued"):
        for d_dir in ("약관", "상품설명서", "핵심설명서", "상품요약서", "사업방법"):
            assert (rag_dir / s_dir / d_dir).is_dir()
    assert not (rag_dir / broken_pdf.name).exists()
    assert selling_pdf.is_file() and discontinued_pdf.is_file()

    org_applied = module.organize_output_pdfs_into_folders(insurer="hyundai", dry_run=False, source_dir=src_dir)
    assert org_applied["moved_count"] == 3
    assert (pdf_dir / "selling" / "약관" / selling_pdf.name).is_file()
    assert (pdf_dir / "selling" / "상품설명서" / manual_pdf.name).is_file()
    assert (pdf_dir / "discontinued" / "약관" / discontinued_pdf.name).is_file()

    manifest = json.loads((rag_dir / "rag_sync_manifest.json").read_text(encoding="utf-8"))
    assert manifest["valid_count"] == 3


def test_clause_chunking_and_ollama_faiss_grouping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """조항 경계 분할과 상품·문서유형 메타데이터 그룹핑 및 단일 FAISS 인덱스 구축을 검증한다."""
    group_meta = {
        "insurer": "hyundai",
        "insurer_name": "현대해상",
        "product_name": "하이카다이렉트자동차보험",
        "doc_type": "약관",
        "sale_status": "selling",
        "period": "20261025_현재",
        "source_file": "hyundai/selling__하이카__20261025_현재__약관.pdf",
    }
    clause_text = (
        "제1조(목적) 이 보험계약은 피보험자가 자동차를 소유·사용·관리하는 동안 발생한 사고를 보상합니다.\n"
        + ("보상 세부 기준 및 자기부담금 안내 문구입니다. " * 25)
        + "\n제2조(보상하지 않는 손해) 고의 또는 무면허 운전으로 발생한 손해는 보상하지 않습니다.\n"
        + ("면책 조항 세부 예외 규정입니다. " * 25)
    )
    chunks = rag_agent.chunk_insurance_documents(
        [Document(page_content=clause_text, metadata={"page": 0})],
        group_meta=group_meta,
        chunk_size=650,
        chunk_overlap=100,
    )
    assert len(chunks) >= 2
    assert chunks[0].page_content.startswith("[현대해상 | 하이카다이렉트자동차보험 | 약관 | selling]")
    assert chunks[0].metadata["product_name"] == "하이카다이렉트자동차보험"
    assert chunks[0].metadata["doc_type"] == "약관"
    assert chunks[0].metadata["chunk_index"] == 0
    assert any("제2조(보상하지 않는 손해)" in c.page_content for c in chunks)

    # PyMuPDFLoader를 모의(stub)로 대체해 실제 PDF 파싱 없이 단일 FAISS 컬렉션 구축을 검증한다.
    pdf_root = tmp_path / "insurance_docs" / "hyundai"
    (pdf_root / "selling" / "약관").mkdir(parents=True)
    (pdf_root / "selling" / "상품설명서").mkdir(parents=True)
    (pdf_root / "selling" / "약관" / "selling__하이카__20261025_현재__약관.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")
    (pdf_root / "selling" / "상품설명서" / "selling__하이카__20261025_현재__상품설명서.pdf").write_bytes(b"%PDF-1.4\n%%EOF\n")

    class _StubLoader:
        def __init__(self, path: str) -> None:
            self.path = path

        def load(self) -> list[Document]:
            if "상품설명서" in self.path:
                return [Document(page_content="【유의사항】 하이카 상품설명서 주요 보장 요약입니다.", metadata={"page": 0})]
            return [Document(page_content="제1조(목적) 하이카 약관 기본 보장 조항입니다.", metadata={"page": 0})]

    monkeypatch.setattr(rag_agent, "PyMuPDFLoader", _StubLoader)
    vs_dir = tmp_path / ".faiss_cache"
    built = rag_agent.build_insurance_faiss_index(
        pdf_folder=tmp_path / "insurance_docs",
        vectorstore_dir=vs_dir,
        embeddings=_FakeOllamaEmbeddings(),
        force_rebuild=True,
    )
    assert built["status"] == "rebuilt"
    assert built["pdf_count"] == 2
    assert built["chunk_count"] == 2
    assert built["doc_type_counts"] == {"약관": 1, "상품설명서": 1}
    assert set(built["product_groups"]["하이카"]) == {"약관", "상품설명서"}
    assert (vs_dir / "insurance.faiss").is_file()
    assert (vs_dir / "insurance.metadata.json").is_file()
