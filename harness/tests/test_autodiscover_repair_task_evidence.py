"""자가 수리 작업문에 '시작 주소를 어떻게 골랐는지'(온보딩 검색 증빙) 요약을 넣는지 검증 (LuckyBoys 2026-11-15).

배경: 메리츠 수리에서 AI 가 받은 증빙은 오류 한 줄뿐이라(시작 주소가 블로그였다는 사실이 빠짐)
    원인을 찾지 못하고 NO_CHANGE 로 끝났다. 수리 체인 2·3단계(PARTNER 수정 → REVIEWER/TESTER 검증)가
    같은 유형을 스스로 고치려면, 공식 호스트·건너뛴 호스트·시작 주소·검색 결과가 작업문에 있어야 한다.
네트워크·LLM 없음: 작업문 문자열만 검사한다.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "harness/mcp/agents/autodiscover_self_repair.py"
REPORT = {"result": "NEEDS_NEW_RULE",
          "failure": {"category": "systematic", "error": "ValueError: start page made no JSON list request",
                      "evidence": ""}}
ONBOARD = {"result": "FOUND", "host": "www.example-insurer.test", "skipped_hosts": ["m.blog.example.test"],
           "start_urls": [{"url": "https://www.example-insurer.test/notice.html", "vars": {}}],
           "results": [{"title": "블로그 글", "url": "https://m.blog.example.test/1"},
                       {"title": "공식 사이트", "url": "https://www.example-insurer.test/notice.html"}]}


def load_module():
    """수리 모듈을 경로로 직접 로드한다."""
    spec = importlib.util.spec_from_file_location("autodiscover_self_repair_evidence", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_task_contains_onboard_search_summary(tmp_path):
    """재현: 작업문에 공식 호스트·건너뛴 호스트·시작 주소·검색 결과가 들어가야 한다(수정 전에는 없음)."""
    path = tmp_path / "onboard_search.json"
    path.write_text(json.dumps(ONBOARD, ensure_ascii=False), encoding="utf-8")
    task = load_module().build_repair_task("sample", REPORT, onboard_path=path)
    for text in ("www.example-insurer.test", "m.blog.example.test", "notice.html", "공식 사이트"):
        assert text in task
    assert len(task) <= load_module().MAX_TASK_CHARS


def test_missing_onboard_file_still_builds_task(tmp_path):
    """온보딩 증빙이 없으면 '없음'으로 적고 작업문은 그대로 만든다."""
    task = load_module().build_repair_task("sample", REPORT, onboard_path=tmp_path / "none.json")
    assert "시작 주소 선택 증빙: 없음" in task


def test_broken_onboard_file_is_reported_not_raised(tmp_path):
    """깨진 JSON 은 예외 대신 '읽기 실패'로 적는다(수리 자체를 막지 않음)."""
    path = tmp_path / "onboard_search.json"
    path.write_text("{broken", encoding="utf-8")
    assert "읽기 실패" in load_module().onboard_summary(path)


@pytest.mark.parametrize("bad", [None, 3, ""])
def test_onboard_summary_rejects_bad_input(bad):
    """잘못된 입력(경로가 아님)은 ValueError."""
    with pytest.raises(ValueError):
        load_module().onboard_summary(bad)


def test_old_call_signature_still_works():
    """기존 호출(name, report)도 그대로 동작한다(회귀 방지)."""
    assert "NEEDS_NEW_RULE" in load_module().build_repair_task("sample", REPORT)
