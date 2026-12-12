"""review_python_source — Ollama 사전 점검 시간도 리뷰 CLI 한도에서 빼는지 테스트 (2026-11-22, LuckyBoys 승인).

[문제(재현 대상)]
  _run_review_job은 리뷰 CLI 한도를 'timeout - focus 테스트 시간'으로만 계산했다.
  그 앞의 _ollama_preflight(최대 수십 초 네트워크 대기) 시간이 빠지지 않아,
  워커 전체 작업 시간이 제출 때 약속한 timeout_seconds를 넘을 수 있었다(systemd 상한에 걸릴 위험).

[고친 뒤 계약]
  - 리뷰 CLI 한도 = timeout - (워커 시작 후 CLI 호출 직전까지 쓴 모든 시간), 최소 1초.
LLM·systemd·네트워크는 실행하지 않는다(시계·subprocess·사전 점검 대역 사용).
"""
import hashlib
import json
from types import SimpleNamespace

import pytest

from harness.mcp.tools import multi_persona_tools as review

ORIGINAL = "def keep():\n    return 1\n"
VERIFIED_OUTPUT = "[출력 검증] 오류=[], 보고서=x\n[최종 검증된 답변]:\n본문\n"
TIMEOUT = 600


class _Clock:
    """monotonic 대역: 사전 점검이 호출될 때만 시간을 앞으로 보낸다."""
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def job(tmp_path, monkeypatch):
    """임시 저장소에 원본·request.json을 만들고 (job_id, clock, CLI 호출 기록)을 돌려준다."""
    monkeypatch.setattr(review, "PROJECT_ROOT", tmp_path)
    source = tmp_path / "sample.py"
    source.write_text(ORIGINAL, encoding="utf-8")
    job_id = "e" * 32
    request_path, _ = review._job_files(job_id)
    request_path.parent.mkdir(parents=True, exist_ok=True)
    request_path.write_text(json.dumps({
        "source_path": "sample.py", "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "timeout_seconds": TIMEOUT, "output_limit": 1000, "error_path": None,
        "auto_apply": False, "test_paths": []}), encoding="utf-8")

    clock = _Clock()
    monkeypatch.setattr(review, "monotonic", clock)
    cli_timeouts = []

    def fake_run(command, **kwargs):
        """리뷰 CLI 호출의 timeout 인자를 기록하고 검증된 출력을 돌려준다."""
        if "pytest" in command:
            return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")
        cli_timeouts.append(kwargs.get("timeout"))
        return SimpleNamespace(returncode=0, stdout=VERIFIED_OUTPUT.encode(), stderr=b"")
    monkeypatch.setattr(review.subprocess, "run", fake_run)
    return job_id, clock, cli_timeouts


def _slow_preflight(clock, seconds):
    """사전 점검 대역: 호출되면 시계를 seconds만큼 진행시키고 '문제 없음(None)'을 돌려준다."""
    def preflight(provider_name):
        clock.now += seconds
        return None
    return preflight


def test_preflight_time_is_deducted_from_cli_timeout(job, monkeypatch):
    """재현: 사전 점검에 100초를 쓰면 리뷰 CLI 한도는 600-100=500초 이하여야 한다."""
    job_id, clock, cli_timeouts = job
    monkeypatch.setattr(review, "_ollama_preflight", _slow_preflight(clock, 100))
    review._run_review_job(job_id)
    assert cli_timeouts and cli_timeouts[0] <= TIMEOUT - 100


def test_no_preflight_delay_keeps_full_timeout(job, monkeypatch):
    """퇴행 방지: 사전 점검이 즉시 끝나면 예전처럼 한도 전체(600초)를 쓴다."""
    job_id, clock, cli_timeouts = job
    monkeypatch.setattr(review, "_ollama_preflight", _slow_preflight(clock, 0))
    review._run_review_job(job_id)
    assert cli_timeouts == [TIMEOUT]


def test_preflight_exceeding_timeout_leaves_minimum_one_second(job, monkeypatch):
    """잘못된 상황: 사전 점검이 한도보다 오래 걸려도 CLI 한도는 0·음수가 아닌 최소 1초."""
    job_id, clock, cli_timeouts = job
    monkeypatch.setattr(review, "_ollama_preflight", _slow_preflight(clock, TIMEOUT + 50))
    review._run_review_job(job_id)
    assert cli_timeouts == [1]
