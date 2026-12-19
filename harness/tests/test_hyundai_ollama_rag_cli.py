"""hyundai_ollama_rag_cli mock HTTP 단위 테스트."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from crawler.multi.hyundai_ollama_rag_cli import embed_chunks, verify_document


class _DummyResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return self._payload


def test_embed_chunks_empty_and_success() -> None:
    """빈 입력은 즉시 반환하고 정상 응답은 embeddings 배열을 반환한다."""
    assert embed_chunks("http://localhost:11434", "nomic-embed-text", []) == []

    with patch("crawler.multi.hyundai_ollama_rag_cli.requests.post") as mock_post:
        mock_post.return_value = _DummyResponse({"embeddings": [[0.1, 0.2, 0.3]]})
        vectors = embed_chunks("http://localhost:11434", "nomic-embed-text", ["약관 청크"])
    assert vectors == [[0.1, 0.2, 0.3]]


def test_embed_chunks_invalid_payload() -> None:
    """embeddings 누락 응답은 ValueError를 발생시킨다."""
    with patch("crawler.multi.hyundai_ollama_rag_cli.requests.post") as mock_post:
        mock_post.return_value = _DummyResponse({"unexpected": True})
        with pytest.raises(ValueError):
            embed_chunks("http://localhost:11434", "nomic-embed-text", ["약관 청크"])


def test_verify_document_returns_trimmed_response() -> None:
    """Ollama /api/generate 응답의 앞뒤 공백을 제거해 반환한다."""
    with patch("crawler.multi.hyundai_ollama_rag_cli.requests.post") as mock_post:
        mock_post.return_value = _DummyResponse({"response": "  키워드1, 키워드2  "})
        out = verify_document(
            "http://localhost:11434",
            "gemma4:12b-it-q4_K_M",
            "a" * 64,
            [{"product_name": "상품A"}],
        )
    assert out == "키워드1, 키워드2"
