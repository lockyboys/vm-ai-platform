"""review_python_source — result.json의 source_unchanged 정확성 테스트 (2026-11-22, LuckyBoys 승인).

[문제(재현 대상)]
  _run_review_job이 source_unchanged를 '자동 적용(_auto_apply) 전에' 계산했다.
  그래서 제안이 원본에 실제로 적용되어 파일이 바뀌어도 result.json에는 source_unchanged=True로 남았다.

[고친 뒤 계약]
  - source_unchanged는 모든 처리(자동 적용·재시도 라운드)가 끝난 '최종 원본'을 제출 당시 해시와 비교한다.
  - 적용됨 → False / 적용 안 됨·되돌림 → True.
LLM·systemd는 실행하지 않는다(subprocess.run 대역 사용).
"""
import hashlib
import json
from types import SimpleNamespace

import pytest

from harness.mcp.tools import multi_persona_tools as review

ORIGINAL = "def keep():\n    return 1\n"
PROPOSED = "def keep():\n    return 2\n"
VERIFIED_OUTPUT = "[출력 검증] 오류=[], 보고서=x\n[최종 검증된 답변]:\n본문\n"


@pytest.fixture
def make_job(tmp_path, monkeypatch):
    """임시 저장소에 원본·테스트·request.json을 만들고 (원본 경로, job_id)를 돌려준다."""
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    source = tmp_path / "sample.py"
    source.write_text(ORIGINAL, encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_sample.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    def make(auto_apply=True):
        job_id = "d" * 32
        request_path, _ = review._job_files(job_id)
        request_path.parent.mkdir(parents=True, exist_ok=True)
        request_path.write_text(json.dumps({
            "source_path": "sample.py", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "timeout_seconds": 600, "output_limit": 1000, "error_path": None,
            "auto_apply": auto_apply, "test_paths": ["tests/test_sample.py"]}), encoding="utf-8")
        return source, job_id
    return make


def _fake_run(test_returncode=0):
    """리뷰 CLI면 검증된 출력+제안 파일, pytest면 지정한 종료 코드."""
    def run(command, **kwargs):
        if "pytest" in command:
            return SimpleNamespace(returncode=test_returncode,
                                   stdout=b"1 passed" if test_returncode == 0 else b"1 failed", stderr=b"")
        out_dir = review.Path(command[command.index("--output-dir") + 1])
        (out_dir / "proposed.py").write_text(PROPOSED, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout=VERIFIED_OUTPUT.encode(), stderr=b"")
    return run


def _result(job_id):
    return json.loads(review._job_files(job_id)[1].read_text(encoding="utf-8"))


def test_applied_proposal_reports_source_changed(make_job, monkeypatch):
    """재현: 제안이 실제 적용되면 source_unchanged는 False여야 한다."""
    source, job_id = make_job()
    monkeypatch.setattr(review.subprocess, "run", _fake_run(test_returncode=0))
    review._run_review_job(job_id)
    result = _result(job_id)
    assert result["auto_apply_result"]["applied"] is True
    assert source.read_text(encoding="utf-8") == PROPOSED
    assert result["source_unchanged"] is False


def test_rolled_back_proposal_reports_source_unchanged(make_job, monkeypatch):
    """되돌림: 테스트 실패로 원본 복구 → source_unchanged는 True."""
    source, job_id = make_job()
    monkeypatch.setattr(review.subprocess, "run", _fake_run(test_returncode=1))
    review._run_review_job(job_id)
    result = _result(job_id)
    assert source.read_text(encoding="utf-8") == ORIGINAL
    assert result["source_unchanged"] is True


def test_auto_apply_off_reports_source_unchanged(make_job, monkeypatch):
    """자동 적용 꺼짐: 제안만 남고 원본 그대로 → True."""
    source, job_id = make_job(auto_apply=False)
    monkeypatch.setattr(review.subprocess, "run", _fake_run())
    review._run_review_job(job_id)
    assert _result(job_id)["source_unchanged"] is True


def test_deleted_source_reports_not_unchanged(make_job, monkeypatch):
    """잘못된 상황: 리뷰 도중 원본이 사라지면 '그대로'라고 보고하면 안 된다(False)."""
    source, job_id = make_job(auto_apply=False)
    base = _fake_run()

    def run(command, **kwargs):
        result = base(command, **kwargs)
        if "pytest" not in command:
            source.unlink()  # 리뷰 CLI가 도는 동안 원본 삭제
        return result
    monkeypatch.setattr(review.subprocess, "run", run)
    review._run_review_job(job_id)
    assert _result(job_id)["source_unchanged"] is False
