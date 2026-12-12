"""review_python_source — 사용자 수정 지시사항(instruction) 전달 및 검증 테스트 (2026-12-08)."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from FastAPI.LangGraph.multi_persona.review_contract import (
    HEADINGS,
    build_review_query,
    validate_review,
)
from harness.mcp.tools import multi_persona_tools as review

REAL_SOURCE = "FastAPI/LangGraph/multi_persona/review_contract.py"
ORIGINAL = "def keep():\n    return 1\n"
PROPOSED = "def keep():\n    return 2\n"
VERIFIED_OUTPUT = "[출력 검증] 오류=[], 보고서=x\n[최종 검증된 답변]:\n본문\n"


def test_build_review_query_includes_user_instruction():
    """사용자 지시사항이 있으면 프롬프트에 포함되고 기존 출력 계약 검증은 그대로 통과한다."""
    instruction = "navigate_url timeout을 최소 300000ms(300초) 이상으로 상향하세요."
    query = build_review_query("sample.py", ORIGINAL, user_instruction=instruction)
    assert "사용자 수정 지시사항" in query
    assert instruction in query
    report = "\n".join(HEADINGS) + "\n```python\n" + ORIGINAL + "\n```"
    assert not validate_review(report, query)


def test_build_review_query_omits_blank_instruction():
    """공백뿐인 지시사항은 프롬프트에 불필요한 섹션을 추가하지 않는다."""
    query = build_review_query("sample.py", ORIGINAL, user_instruction="   \n  ")
    assert "사용자 수정 지시사항" not in query


def test_dry_run_plan_includes_instruction_and_cli_arg():
    """dry_run 계획에 정제된 instruction과 --instruction-path 인자가 포함된다."""
    plan = asyncio.run(
        review.review_python_source(
            REAL_SOURCE,
            instruction="  timeout을 3000000ms로 유지하세요.  ",
        )
    )
    assert plan["executed"] is False
    assert plan["instruction"] == "timeout을 3000000ms로 유지하세요."
    assert "--instruction-path" in plan["review_command"]


def test_dry_run_blank_instruction_normalizes_to_none():
    """공백뿐인 instruction은 None으로 정규화되고 --instruction-path를 넘기지 않는다."""
    plan = asyncio.run(review.review_python_source(REAL_SOURCE, instruction="   "))
    assert plan["instruction"] is None
    assert "--instruction-path" not in plan["review_command"]


@pytest.mark.parametrize("bad", [123, ["a"], "x" * (review.MAX_INSTRUCTION_CHARS + 1)])
def test_invalid_instruction_rejected(bad):
    """문자열이 아니거나 최대 길이를 초과한 instruction은 시작 전에 ValueError로 거부한다."""
    with pytest.raises(ValueError):
        asyncio.run(review.review_python_source(REAL_SOURCE, instruction=bad))


def test_worker_passes_instruction_path_in_round1_and_feedback_rounds(tmp_path, monkeypatch):
    """워커가 1라운드와 피드백 라운드 모두에 0600 instruction.txt와 --instruction-path를 전달한다."""
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    cli = tmp_path / "fake_cli.py"
    cli.write_text("", encoding="utf-8")
    monkeypatch.setattr(review, "REVIEW_SOURCE", cli)
    (tmp_path / "tests").mkdir()
    test_file = tmp_path / "tests/test_sample.py"
    test_file.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    source = tmp_path / "sample.py"
    source.write_text(ORIGINAL, encoding="utf-8")

    class _FakeLaunch:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def fake_exec(*args, **kwargs):
        return _FakeLaunch()

    monkeypatch.setattr(review.asyncio, "create_subprocess_exec", fake_exec)
    job = asyncio.run(
        review.review_python_source(
            "sample.py",
            dry_run=False,
            auto_apply=True,
            test_paths=["tests/test_sample.py"],
            instruction="navigate_url timeout >= 300000ms",
        )
    )
    cli_commands = []

    def fake_run(command, **kwargs):
        cli_commands.append(list(command))
        out_dir = review.Path(command[command.index("--output-dir") + 1])
        (out_dir / "proposed.py").write_text(PROPOSED, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=VERIFIED_OUTPUT.encode(), stderr=b"")

    monkeypatch.setattr(review.subprocess, "run", fake_run)
    # 1라운드는 부분 적용(partial=True)으로 끝나 2라운드 피드백이 실행되도록 유도한다.
    apply_calls = {"count": 0}

    def fake_apply(src, prop, job_dir, request, budget, expected_sha256=None):
        apply_calls["count"] += 1
        if apply_calls["count"] == 1:
            return {
                "auto_apply": True,
                "applied": True,
                "partial": True,
                "rolled_back": False,
                "tests_passed_before": 0,
                "tests_passed_after": 1,
                "tests_total": 2,
                "reason": "partial",
            }
        return {
            "auto_apply": True,
            "applied": True,
            "partial": False,
            "rolled_back": False,
            "tests_passed_before": 1,
            "tests_passed_after": 2,
            "tests_total": 2,
            "reason": "all passed",
        }

    monkeypatch.setattr(review, "_auto_apply", fake_apply)
    monkeypatch.setattr(review, "_write_focus_feedback", lambda *a, **k: None)

    review._run_review_job(job["job_id"])
    request_path, result_path = review._job_files(job["job_id"])
    instruction_file = request_path.parent / "instruction.txt"

    assert instruction_file.is_file()
    assert instruction_file.stat().st_mode & 0o077 == 0
    assert instruction_file.read_text(encoding="utf-8") == "navigate_url timeout >= 300000ms"
    assert len(cli_commands) == 2
    for cmd in cli_commands:
        assert "--instruction-path" in cmd
        assert cmd[cmd.index("--instruction-path") + 1] == str(instruction_file)
    result = json.loads(result_path.read_text(encoding="utf-8"))
    assert result["instruction"] == "navigate_url timeout >= 300000ms"
