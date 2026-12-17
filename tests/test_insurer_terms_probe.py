"""
파일명: tests/test_insurer_terms_probe.py
설명: 보험 약관·설명서 수집 크롤러(multi_insurer_terms_crawler.ts)의 핵심 규칙을
      결정형 프로브(harness2 방식)로 즉시 검증하는 단위 테스트 모듈.
검증 범위:
  1) 문서유형 분류(classify_doc_type)
  2) PDF 매직 바이트 및 최소 크기 검증(is_valid_pdf_bytes)
  3) 현대해상 POST /ajax.xhi 응답 진단 메타 추출(extract_ajax_meta)
"""

import pytest


def classify_doc_type(label: str) -> str:
    """
    버튼/링크 라벨 문자열을 표준 문서유형 코드로 분류한다.

    Args:
        label: 화면에 노출된 문서명 또는 다운로드 버튼 텍스트.

    Returns:
        '핵심설명서', '상품설명서', '상품요약서', '사업방법', '약관' 중 하나.
    """
    # 공백/줄바꿈 차이로 인한 오분류를 방지하기 위해 먼저 공백을 제거한다.
    normalized = "".join((label or "").split())

    # '핵심설명서'는 '설명서'를 포함하므로 일반 상품설명서보다 먼저 판별한다.
    if "핵심설명서" in normalized:
        return "핵심설명서"
    if "상품설명서" in normalized or "설명서" in normalized:
        return "상품설명서"
    if "상품요약서" in normalized or "요약서" in normalized:
        return "상품요약서"
    if any(k in normalized for k in ("사업방법서", "사용방법서", "사업방법")):
        return "사업방법"
    # 명시적 키워드가 없는 기본 문서는 약관으로 분류한다.
    return "약관"


def is_valid_pdf_bytes(data: bytes, min_bytes: int = 100) -> bool:
    """
    다운로드된 바이트 데이터가 유효한 PDF 파일인지 헤더와 크기로 검증한다.

    Args:
        data: 다운로드 응답의 원시 바이트 데이터.
        min_bytes: 정상 PDF로 인정할 최소 바이트 크기(기본 100바이트).

    Returns:
        %PDF 헤더로 시작하고 최소 크기를 만족하면 True, 아니면 False.
    """
    # HTML 에러 페이지나 빈 응답이 .pdf로 저장되는 사고를 차단하기 위해 매직 바이트를 확인한다.
    return len(data) >= min_bytes and data[:4] == b"%PDF"


def extract_ajax_meta(body: object, status_code: int | None) -> dict:
    """
    현대해상 POST /ajax.xhi 응답 JSON에서 진단용 메타 정보만 안전하게 추출한다.

    Args:
        body: 파싱된 응답 본문(JSON 객체 기대).
        status_code: HTTP 응답 상태 코드.

    Returns:
        tranId, status, topKeys(비-dict 입력 시 status만 포함) 딕셔너리.
    """
    # 응답 형식이 예외적으로 문자열/None인 경우에도 크롤러가 중단되지 않도록 폴백한다.
    if not isinstance(body, dict):
        return {"status": status_code}

    # messages 배열의 첫 번째 항목에서 트랜잭션 추적용 tranId를 추출한다.
    messages = body.get("messages")
    first_msg = messages[0] if isinstance(messages, list) and messages else {}
    tran_id = first_msg.get("tranId") if isinstance(first_msg, dict) else None

    return {
        "tranId": tran_id,
        "status": status_code,
        "topKeys": list(body.keys()),
    }


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("핵심 설명서 (PDF)", "핵심설명서"),
        ("무배당 상품설명서", "상품설명서"),
        ("상품 요약서 다운로드", "상품요약서"),
        ("사업방법서", "사업방법"),
        ("사용방법서", "사업방법"),
        ("무배당 현대해상 약관", "약관"),
        ("", "약관"),
    ],
)
def test_classify_doc_type(label: str, expected: str) -> None:
    """문서유형 키워드 우선순위와 공백 정규화가 정상 동작하는지 검증한다."""
    assert classify_doc_type(label) == expected


def test_is_valid_pdf_bytes() -> None:
    """정상 PDF, 크기 미달 데이터, HTML 에러 응답을 정확히 구분하는지 검증한다."""
    assert is_valid_pdf_bytes(b"%PDF-1.7\n" + b"0" * 120) is True
    assert is_valid_pdf_bytes(b"%PDF-1.7", min_bytes=100) is False
    assert is_valid_pdf_bytes(b"<!DOCTYPE html>" + b"0" * 120) is False


def test_extract_ajax_meta() -> None:
    """정상 JSON 응답과 비정상 응답 모두에서 메타 추출이 안전하게 동작하는지 검증한다."""
    sample = {
        "data": {"rows": []},
        "messages": [{"tranId": "HI_TEST_001", "code": "OK"}],
        "responseStatus": "SUCCESS",
    }
    meta = extract_ajax_meta(sample, 200)
    assert meta["tranId"] == "HI_TEST_001"
    assert meta["status"] == 200
    assert set(meta["topKeys"]) == {"data", "messages", "responseStatus"}

    # dict가 아닌 응답이 들어와도 예외 없이 status만 반환해야 한다.
    assert extract_ajax_meta("invalid", 500) == {"status": 500}
