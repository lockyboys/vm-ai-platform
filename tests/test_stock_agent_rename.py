# tests/test_stock_agent_rename.py
# 2026-12-09 LuckyBoys 요청: 폴더명 오타 stack_agent → stock_agent 변경 회귀 테스트.
"""폴더명 변경이 import·실행 허용 목록·크론 등록 줄에 빠짐없이 반영됐는지 검증한다.

검증 항목
1. stack_agent/ 폴더가 더 이상 없고 stock_agent/ 에 주요 에이전트 파일이 있다.
2. 프로젝트 .py 파일 중 'from stack_agent' / 'import stack_agent' / '/stack_agent/' 경로를
   실제 코드로 쓰는 줄이 없다(이력 주석은 허용).
3. stock_agent 의 주요 모듈이 문법 오류 없이 컴파일된다(import 부작용을 피하려고 compile 만 한다).
4. 실행 허용 목록(EXECUTION_ROOTS)에 stock_agent 가 있고, 잘못된 입력인 옛 경로
   stack_agent/*.py 는 거부된다.
5. 크론 등록 스크립트의 ENTRY 가 새 경로를 가리킨다.
"""
import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 폴더명 변경 대상 중 운영에 쓰이는 핵심 파일
CORE_FILES = (
    "global_stock_agent.py",
    "score_korea20_agent.py",
    "korea_daily_report_agent.py",
    "verify_triple_save.py",
)
# 주석이 아닌 코드에서 옛 폴더명을 쓰는 패턴(import 문, 경로 문자열)
OLD_CODE_PATTERN = re.compile(r"^\s*(from\s+stack_agent\b|import\s+stack_agent\b)|/stack_agent/")
# 검사에서 제외할 폴더(가상환경·캐시·하네스 실행 기록 보관소)
SKIP_PARTS = {"venv", ".venv", ".git", "__pycache__", "node_modules", "memory"}
# 폴더명 변경 작업용 일회성 스크립트는 옛 이름을 문자열로 다루므로 제외한다.
# 이 테스트 파일 자체도 검사 패턴·설명에 옛 이름을 담고 있어 제외한다.
SKIP_FILES = {
    "test_stock_agent_rename.py",
    "rename_stack_to_stock_agent_20261209.py",
    "patch_stock_agent_refs_20261209.py",
    "diag_list_stack_agent_20261209.py",
}


def test_folder_renamed():
    """옛 폴더는 없고 새 폴더에 핵심 파일이 모두 있어야 한다."""
    assert not (ROOT / "stack_agent").exists()
    for name in CORE_FILES:
        assert (ROOT / "stock_agent" / name).is_file(), name


def test_no_old_name_in_code():
    """이력 주석(# ...)을 뺀 코드 줄에 옛 폴더명이 남아 있으면 실패한다."""
    offenders = []
    for path in ROOT.rglob("*.py"):
        if SKIP_PARTS & set(path.parts) or path.name in SKIP_FILES:
            continue
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            if OLD_CODE_PATTERN.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{no}")
    assert offenders == []


@pytest.mark.parametrize("name", CORE_FILES)
def test_core_files_compile(name):
    """핵심 파일이 문법상 올바른지 compile 로 확인한다(실행·import 부작용 없음)."""
    source = (ROOT / "stock_agent" / name).read_text(encoding="utf-8")
    compile(source, name, "exec")


def test_package_resolvable():
    """stock_agent.global_stock_agent 가 import 경로에서 찾아져야 한다."""
    assert importlib.util.find_spec("stock_agent.global_stock_agent") is not None


def test_execution_roots_and_reject_old_path():
    """허용 목록에 새 폴더가 있고, 옛 경로(잘못된 입력)는 거부돼야 한다."""
    from harness.mcp.tools import execution_tools as et

    assert (et.PROJECT_ROOT / "stock_agent").resolve() in et.EXECUTION_ROOTS
    assert (et.PROJECT_ROOT / "stack_agent").resolve() not in et.EXECUTION_ROOTS
    with pytest.raises((ValueError, FileNotFoundError)):
        et._resolve_source_path("stack_agent/score_korea20_agent.py")


@pytest.mark.parametrize("module_file", [
    "crontab/register_korea_daily_report_agent.py",
    "crontab/register_global_stock_agent.py",
])
def test_cron_entries_use_new_path(module_file):
    """크론 등록 스크립트의 ENTRY 문자열이 새 경로를 쓰는지 소스 수준에서 확인한다."""
    text = (ROOT / module_file).read_text(encoding="utf-8")
    assert "/stock_agent/" in text
    code = [l for l in text.splitlines() if not l.lstrip().startswith("#")]
    assert not any("/stack_agent/" in l for l in code)
