# -*- coding: utf-8 -*-
"""
rename_stack_to_stock_agent_20261209.py
======================================
목적(2026-12-09, LuckyBoys 요청)
- 오타 폴더명 stack_agent/ 를 stock_agent/ 로 바꾼다.
- 하네스 source_rename 도구는 '같은 폴더 안 파일명 변경'만 지원해 폴더 이동이 불가하므로
  이 스크립트가 `git mv` 로 폴더를 통째로 옮긴다.
  `git mv <폴더> <새폴더>` 는 디렉터리 자체를 rename 하므로 추적 파일은 이력(rename)이 유지되고,
  미추적 파일(install_pykrx.py, __pycache__)도 같은 디렉터리에 있어 함께 옮겨진다.
- 파일 내용은 바꾸지 않는다. 참조 문자열(import, 경로, 주석) 수정은 source_patch 로 따로 한다.

모드(input_text 첫 줄로 넘긴다. argv 허용 목록을 건드리지 않기 위함)
  preview : 옮길 파일 목록과 사전 조건만 출력한다. 아무것도 바꾸지 않는다(dry-run).
  apply   : 사전 조건 확인 → git mv → 재조회로 결과를 검증한다.

안전 원칙
- 대상 폴더(stock_agent/)가 이미 있으면 덮어쓰지 않고 중단한다.
- 옮기기 전·후 파일 목록(상대 경로)이 같지 않으면 실패로 보고한다.
"""
import subprocess
import sys
from pathlib import Path

# 이 파일은 FastAPI/LangGraph/ 아래에 있으므로 두 단계 위가 프로젝트 루트다.
PROJECT_ROOT = Path(__file__).resolve().parents[2]
OLD = "stack_agent"   # 기존(오타) 폴더명
NEW = "stock_agent"   # 바꿀 폴더명


def files_under(folder: str) -> list[str]:
    """folder 아래 모든 파일을 folder 기준 상대 경로 목록으로 돌려준다(정렬)."""
    base = PROJECT_ROOT / folder
    return sorted(str(p.relative_to(base)) for p in base.rglob("*") if p.is_file())


def git(*args: str) -> str:
    """프로젝트 루트에서 git 명령을 실행하고 표준출력을 돌려준다. 실패하면 예외."""
    result = subprocess.run(["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 실패: {result.stderr.strip()}")
    return result.stdout


def main() -> None:
    mode = sys.stdin.readline().strip()
    if mode not in {"preview", "apply"}:
        raise SystemExit("input_text 로 preview 또는 apply 필요")

    # 사전 조건: 원본 폴더 존재, 대상 폴더 없음.
    if not (PROJECT_ROOT / OLD).is_dir():
        raise SystemExit(f"{OLD}/ 폴더 없음")
    if (PROJECT_ROOT / NEW).exists():
        raise SystemExit(f"{NEW}/ 가 이미 있어 중단(덮어쓰기 방지)")

    before = files_under(OLD)
    tracked = git("ls-files", OLD).split()
    print(f"[{mode}] {OLD}/ 파일 {len(before)}개 (git 추적 {len(tracked)}개)")
    for name in before:
        print(" -", name)

    if mode == "preview":
        print(f"[preview] 실행 예정: git mv {OLD} {NEW}  (아무것도 바꾸지 않음)")
        return

    git("mv", OLD, NEW)

    # 사후 검증: 원본 폴더가 없어지고, 새 폴더의 파일 목록이 이전과 같아야 한다.
    after = files_under(NEW)
    if (PROJECT_ROOT / OLD).exists():
        raise RuntimeError(f"{OLD}/ 가 아직 남아 있음")
    if after != before:
        raise RuntimeError(f"파일 목록 불일치: 이전 {len(before)} / 이후 {len(after)}")
    print(f"[apply] 완료: {NEW}/ 파일 {len(after)}개, 목록 일치")
    print(git("status", "--short", "--", OLD, NEW))


if __name__ == "__main__":
    main()
