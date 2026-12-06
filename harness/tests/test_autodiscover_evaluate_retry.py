"""이동 중 evaluate 재시도 (LuckyBoys 2026-11-22 17:06·17:12 'Execution context was destroyed' 재현)."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"


def load():
    """탐색기를 경로로 로드한다."""
    sys.path.insert(0, str(ROOT))
    spec = importlib.util.spec_from_file_location("explorer_eval_retry", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_reproduce_navigation_error_is_retried():
    """재현: 첫 호출이 문맥 소멸 오류여도 로드를 기다린 뒤 다시 불러 값을 돌려준다."""
    calls, waits = [], []

    def evaluate(js):
        calls.append(js)
        if len(calls) == 1:
            raise RuntimeError("Page.evaluate: Execution context was destroyed, most likely because of a navigation")
        return 42

    assert load().retry_on_navigation(evaluate, lambda: waits.append(1))("x") == 42 and len(waits) == 1


def test_other_errors_and_last_try_raise():
    """다른 오류는 바로, 이동 오류도 마지막 시도면 올린다."""
    module = load()

    def boom(_js):
        raise RuntimeError("other")
    with pytest.raises(RuntimeError):
        module.retry_on_navigation(boom, lambda: None)("x")

    def always(_js):
        raise RuntimeError("Execution context was destroyed")
    with pytest.raises(RuntimeError):
        module.retry_on_navigation(always, lambda: None, 2)("x")


@pytest.mark.parametrize("args", [(None, lambda: None), (lambda: 1, None), (lambda: 1, lambda: None, 0),
                                  (lambda: 1, lambda: None, True)])
def test_bad_input(args):
    """잘못된 입력 → ValueError."""
    with pytest.raises(ValueError):
        load().retry_on_navigation(*args)
