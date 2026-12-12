"""review_python_source — test_paths 없는 자동 적용 차단 테스트 (2026-11-22, LuckyBoys 선택: '제안만 남김').

[문제(재현 대상)]
  config.MULTI_PERSONA_REVIEW_AUTO_APPLY = True 상태에서 test_paths 없이 dry_run=False로 제출하면
  워커가 '문법 컴파일'만 보고 원본 소스를 덮어썼다(동작이 달라져도 되돌리지 않음 → 원본 보존 지침 위반).

[고친 뒤 계약]
  - test_paths가 비어 있으면 자동 적용을 끄고(auto_apply=False) 리뷰·제안 파일(proposed.py)만 남긴다.
  - 꺼진 이유는 plan/request/result의 auto_apply_skipped_reason에 남는다.
  - test_paths가 있으면 스스로 고치는 기능(적용→검증→되돌림→재시도)은 예전과 똑같다.
LLM·systemd는 실행하지 않는다(subprocess 대역 사용).
"""
import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest

from harness.mcp.tools import multi_persona_tools as review

# 실제 저장소에 있는 소스·테스트(제출 단계 dry-run 검사용, 내용은 읽기만 한다)
REAL_SOURCE = "FastAPI/LangGraph/multi_persona/review_contract.py"
REAL_TEST = "harness/tests/test_review_output_contract.py"

ORIGINAL = "def keep():\n    return 1\n"
PROPOSED = "def keep():\n    return 2\n"
VERIFIED_OUTPUT = "[출력 검증] 오류=[], 보고서=x\n[최종 검증된 답변]:\n본문\n"


@pytest.mark.parametrize("empty", [None, []])
def test_auto_apply_turns_off_without_test_paths(empty):
    """재현: 자동 적용을 켜고(test_paths 없음/빈 목록) 제출하면 계획에 auto_apply=False와 이유가 나와야 한다."""
    plan = asyncio.run(review.review_python_source(REAL_SOURCE, auto_apply=True, test_paths=empty))
    assert plan["executed"] is False
    assert plan["auto_apply"] is False
    assert plan["auto_apply_skipped_reason"]          # 사람이 읽을 이유가 비어 있지 않다


def test_auto_apply_kept_with_test_paths():
    """스스로 고치는 기능 유지: test_paths가 있으면 auto_apply=True 그대로, 이유는 없다."""
    plan = asyncio.run(review.review_python_source(REAL_SOURCE, auto_apply=True, test_paths=[REAL_TEST]))
    assert plan["auto_apply"] is True
    assert plan["auto_apply_skipped_reason"] is None


def test_auto_apply_false_has_no_skip_reason():
    """사용자가 직접 끈 경우는 '건너뜀'이 아니므로 이유를 붙이지 않는다."""
    plan = asyncio.run(review.review_python_source(REAL_SOURCE, auto_apply=False))
    assert plan["auto_apply"] is False
    assert plan["auto_apply_skipped_reason"] is None


def test_submitted_job_without_tests_never_overwrites_source(tmp_path, monkeypatch):
    """끝까지 재현: 제출(dry_run=False) → 워커 실행 → 원본은 그대로, 제안 파일만 남는다."""
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    cli = tmp_path / "fake_cli.py"
    cli.write_text("", encoding="utf-8")
    monkeypatch.setattr(review, "REVIEW_SOURCE", cli)  # 기본 provider CLI를 임시 파일로 대체
    source = tmp_path / "sample.py"
    source.write_text(ORIGINAL, encoding="utf-8")

    class _FakeLaunch:
        """sudo systemd-run 대역: 유닛 등록이 성공한 것처럼 종료 코드 0을 돌려준다."""
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        return _FakeLaunch()

    monkeypatch.setattr(review.asyncio, "create_subprocess_exec", fake_exec)
    job = asyncio.run(review.review_python_source("sample.py", dry_run=False, auto_apply=True))
    assert job["state"] == "running" and job["auto_apply"] is False

    request_path, result_path = review._job_files(job["job_id"])
    assert json.loads(request_path.read_text(encoding="utf-8"))["auto_apply"] is False

    def fake_run(command, **kwargs):
        """리뷰 CLI 대역: 검증된 출력과 제안 파일을 만든다(pytest 호출은 오면 안 되지만 와도 통과)."""
        if "pytest" in command:
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        out_dir = review.Path(command[command.index("--output-dir") + 1])
        (out_dir / "proposed.py").write_text(PROPOSED, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=VERIFIED_OUTPUT.encode(), stderr=b"")

    monkeypatch.setattr(review.subprocess, "run", fake_run)
    review._run_review_job(job["job_id"])
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["success"] is True                                   # 리뷰 자체는 성공
    assert result["auto_apply_result"]["auto_apply"] is False          # 적용은 하지 않음
    assert source.read_text(encoding="utf-8") == ORIGINAL              # 원본 보존
    assert hashlib.sha256(source.read_bytes()).hexdigest() == result["source_sha256"]
    assert (request_path.parent / "proposed.py").read_text(encoding="utf-8") == PROPOSED
