# -*- coding: utf-8 -*-
"""
diag_list_stack_agent_20261209.py
================================
목적(2026-12-09, LuckyBoys 요청: stack_agent → stock_agent 폴더명 변경 사전 조사)
- 읽기 전용 진단 스크립트다. 파일을 만들거나 고치거나 지우지 않는다.
- stack_agent/ 폴더 아래의 모든 파일(하위 폴더 포함)을 상대 경로·크기와 함께 출력한다.
- 프로젝트 전체 텍스트 파일에서 'stack_agent' 문자열을 참조하는 파일 경로를 출력한다
  (source_search 는 결과 수 제한이 있어 전수 확인용으로 따로 만든다).
- 크론탭(crontab -l) 내용은 subprocess 를 쓰지 않기 위해 여기서 읽지 않는다.
실행: 하네스 mcp_codex_apps_run_python_source(path=이 파일) 로만 실행한다.
"""
import os
from pathlib import Path

# 이 파일은 FastAPI/LangGraph/ 아래에 있으므로 두 단계 위가 프로젝트 루트다.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
TARGET_DIR = PROJECT_ROOT / "stack_agent"          # 이름을 바꿀 대상 폴더
KEYWORD = "stack_agent"                            # 참조를 찾을 문자열
# 참조 검색에서 제외할 폴더(가상환경·캐시·git 내부·실행 기록 보관소)
SKIP_DIRS = {".git", "venv", ".venv", "node_modules", "__pycache__", ".pytest_cache"}
# 참조 검색 대상 확장자(텍스트 파일만)
TEXT_EXT = {".py", ".md", ".json", ".txt", ".sh", ".yaml", ".yml", ".toml", ".ini", ".cfg"}


def list_target_files():
    """stack_agent/ 아래 모든 파일을 (상대경로, 바이트) 로 출력한다."""
    print(f"== {TARGET_DIR.relative_to(PROJECT_ROOT)}/ 파일 목록 ==")
    if not TARGET_DIR.is_dir():
        print("폴더 없음")
        return
    for path in sorted(TARGET_DIR.rglob("*")):
        if path.is_file():
            print(f"{path.relative_to(PROJECT_ROOT)}\t{path.stat().st_size}")
    print(f"== stock_agent/ 존재 여부: {(PROJECT_ROOT / 'stock_agent').exists()} ==")


def find_references():
    """프로젝트 전체에서 KEYWORD 를 포함한 텍스트 파일과 등장 횟수를 출력한다."""
    print(f"== '{KEYWORD}' 참조 파일 ==")
    for root, dirs, files in os.walk(PROJECT_ROOT):
        # 제외 폴더는 하위 탐색을 막는다.
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = Path(root) / name
            if path.suffix.lower() not in TEXT_EXT:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            count = text.count(KEYWORD)
            if count:
                print(f"{path.relative_to(PROJECT_ROOT)}\t{count}")


if __name__ == "__main__":
    list_target_files()
    find_references()
