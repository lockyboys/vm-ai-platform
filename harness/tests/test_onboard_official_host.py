"""온보딩 시작 URL이 블로그·카페 호스트로 잡히는 문제 재현·수정 검증 (LuckyBoys 2026-11-15 "A+B 처리").

배경(실측 증빙: outputs/insurance_docs/meritz/onboard_search.json, 2026-11-14 12:50)
    '메리츠화재 약관 공시실' 검색 1·2위가 네이버 블로그였고, search_start_urls 가 '첫 결과의 호스트'를
    공식 사이트로 보아 start_urls 를 m.blog.naver.com 으로 잡았다. 이후 자동 탐색·자기 수리는
    블로그 페이지에서 '약관' PDF 를 찾다 실패했다(NEEDS_NEW_RULE → REPAIR_FAILED).
수정 규칙(사이트 이름 하드코딩 없음)
    config.SPS_WEB_SEARCH['onboard_excluded_hosts'] 에 적힌 '공식 사이트가 아닌 호스트'(블로그·카페 등,
    도메인 끝 일치)를 건너뛰고, 남은 결과 중 첫 결과의 호스트를 고른다. 남는 결과가 없으면
    WEB_SEARCH_NO_OFFICIAL_HOST 로 실패를 숨기지 않고 보고한다.
네트워크 없음: search_fn 대역으로 검색 결과를 넣는다.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/public_document_catalog_collector.py"

# 2026-11-14 실제 검색 결과 순서(제목·URL만, 본문 생략)
MERITZ_RESULTS = [
    {"title": "메리츠화재 상품공시실, 약관 5분 만에 찾기 : 네이버 블로그",
     "url": "https://m.blog.naver.com/businessdong/223465998205", "content": ""},
    {"title": "[손해보험] 메리츠화재 보험약관 검색 바로가기 : 네이버 블로그",
     "url": "https://m.blog.naver.com/ideainus6477/222489393723", "content": ""},
    {"title": "메리츠화재 공식 사이트", "url": "https://www.meritzfire.com/compensation.do", "content": ""},
    {"title": "새로운 메리츠화재 홈페이지로 이동합니다.", "url": "https://www.meritzfire.com/mig-info.html", "content": ""},
    {"title": "손해보험협회 소비자포털", "url": "https://consumer.knia.or.kr/disclosure/company/All/01.do", "content": ""},
]
REQUEST = {"company_name": "메리츠화재", "document_keyword": "약관"}


def load_module():
    """수집기를 경로로 직접 로드한다(기존 테스트와 같은 방식)."""
    spec = importlib.util.spec_from_file_location("catalog_collector_onboard_host", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_search(results):
    """web_search 의 search_fn 대역: (query, limit) → 고정 결과."""
    return lambda query, limit: list(results)


def test_reproduce_blog_first_result_is_not_chosen_as_official_host():
    """재현: 블로그가 1위여도 공식 호스트(meritzfire)를 골라야 한다(수정 전에는 m.blog.naver.com)."""
    found = load_module().search_start_urls(dict(REQUEST), fake_search(MERITZ_RESULTS))
    assert found["result"] == "FOUND"
    assert found["host"] == "www.meritzfire.com"
    assert [s["url"] for s in found["start_urls"]] == [
        "https://www.meritzfire.com/compensation.do", "https://www.meritzfire.com/mig-info.html"]
    assert found["skipped_hosts"] == ["m.blog.naver.com"]          # 왜 건너뛰었는지 증빙에 남긴다


def test_only_blog_results_report_no_official_host():
    """잘못된 입력(블로그 결과뿐): 추측으로 블로그를 고르지 않고 실패를 보고한다."""
    found = load_module().search_start_urls(dict(REQUEST), fake_search(MERITZ_RESULTS[:2]))
    assert found["result"] == "WEB_SEARCH_NO_OFFICIAL_HOST"
    assert "start_urls" not in found


def test_first_official_result_keeps_old_behavior():
    """공식 사이트가 1위면 예전과 같은 결과(회귀 없음)."""
    found = load_module().search_start_urls(dict(REQUEST), fake_search(MERITZ_RESULTS[2:]))
    assert found["result"] == "FOUND" and found["host"] == "www.meritzfire.com"
    assert found["skipped_hosts"] == []


@pytest.mark.parametrize("host, expected", [
    ("m.blog.naver.com", True), ("blog.naver.com", True), ("cafe.naver.com", True),
    ("someone.tistory.com", True), ("www.meritzfire.com", False), ("naver.com.evil.example", False),
    ("notblog.naver.com", False),
])
def test_excluded_host_matches_domain_suffix_only(host, expected):
    """도메인 끝 일치만 제외한다(부분 문자열로 엉뚱한 호스트를 빼지 않음)."""
    assert load_module().is_excluded_onboard_host(host) is expected


@pytest.mark.parametrize("bad", [None, "", 3, b"blog.naver.com"])
def test_excluded_host_rejects_bad_input(bad):
    """잘못된 입력(호스트가 문자열이 아니거나 빈 값)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().is_excluded_onboard_host(bad)
