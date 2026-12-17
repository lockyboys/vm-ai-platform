# =============================================================================
# 파일명: web_search.py
# 프로젝트: SPS Video Agent
# 버전: 1.0.1
#
# [파일 목적]
# 기존 SPS 공통 웹 검색 함수를 이용하여 영상 분석 근거를 수집한다.
#
# [공통 모듈 재사용]
# common.common_function.web_search
# common.common_function.WebSearchUnavailable
# common.common_function.now_kst_iso
# common.common_function.logger
#
# [설계 원칙]
# 1. Tavily API 직접 호출 금지.
# 2. API KEY 중복 관리 금지.
# 3. 검색 설정은 루트 config.py에서 관리한다.
# 4. 검색 결과와 사실 검증 결과를 구분한다.
# 5. 기존 공통 소스를 수정하지 않는다.
# =============================================================================

import hashlib

from common.common_function import (
    web_search,
    WebSearchUnavailable,
    now_kst_iso,
    logger,
)


def search_evidence(
    query: str,
    max_results: int | None = None,
    *,
    search_fn=None,
) -> list[dict]:
    """
    SPS 공통 웹 검색 함수를 이용하여 분석 근거를 수집한다.

    Args:
        query: 개인정보를 제거한 검색 질의.
        max_results: 최대 검색 결과 수.
                    None이면 config.py 기본값을 사용한다.
        search_fn: 실제 API 호출을 대체하는 테스트 함수.

    Returns:
        검색 출처 및 검증 상태가 포함된 근거 목록.

    Raises:
        ValueError: 잘못된 검색 입력.
        WebSearchUnavailable: 웹 검색 서비스 사용 불가.
    """

    try:
        # 검색어 검증, 결과 수 제한, URL 검증 및
        # 중복 제거는 기존 공통 함수에서 처리한다.
        results = web_search(
            query=query,
            max_results=max_results,
            search_fn=search_fn,
        )

    except WebSearchUnavailable:
        # API KEY나 검색어 등 민감한 정보는 기록하지 않는다.
        logger.warning("영상 분석 웹 검색 서비스 사용 불가")
        raise

    evidence = []

    for item in results:

        # 검색 질의와 출처 URL을 조합하여 근거 ID를 생성한다.
        evidence_id = hashlib.sha256(
            f"{query.strip()}|{item['url']}".encode("utf-8")
        ).hexdigest()

        # 공통 함수가 반환하지 않는 정보는 임의로 생성하지 않는다.
        evidence.append({
            "evidence_id": evidence_id,
            "query": query.strip(),
            "source_url": item["url"],
            "source_date": None,
            "title": item["title"],
            "summary": item["content"],
            "retrieved_at": now_kst_iso(),
            "verified_at": None,
            "verification_status": "검증 필요",
        })

    logger.info("웹 검색 근거 수집: %d건", len(evidence))

    return evidence
