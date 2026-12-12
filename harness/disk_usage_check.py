# -*- coding: utf-8 -*-
"""
disk_usage_check.py — 개발기(turing-enigma-dev) 디스크 사용량 '읽기 전용' 점검 스크립트

[목적]
  - 개발기 디스크 부족 원인을 찾기 위해 파일시스템 사용률과 큰 디렉터리를 조회한다.
  - 아무 파일도 삭제/수정하지 않는다. (sudo, ssh, curl 사용 안 함)

[출력]
  1) df -h 결과 (파일시스템별 사용률)
  2) 주요 경로별 상위 하위 디렉터리 크기 (du -xh --max-depth=1, 큰 순서 상위 20개)
  3) 자주 커지는 후보 경로(캐시/모델/로그/백업)의 크기

[공통 설정]
  - 사용자 일반 지침 4번에 따라 루트 config.py 를 불러와 프로젝트 경로를 참고한다.
  - DB 작업이 없으므로 common/database.py 는 사용하지 않는다(불필요한 DB 연결 방지).
    config import 가 실패해도 점검은 기본 경로(/data/vm_project)로 계속한다.
"""

import os
import shutil
import subprocess
import sys

# ------------------------------------------------------------------
# 프로젝트 루트 결정: config.py 에 경로 상수가 있으면 사용, 없으면 기본값
# ------------------------------------------------------------------
PROJECT_ROOT = "/data/vm_project"
try:
    sys.path.insert(0, PROJECT_ROOT)
    import config  # noqa: F401  (공통 설정 로딩 확인용)
    PROJECT_ROOT = getattr(config, "PROJECT_ROOT", PROJECT_ROOT)
    CONFIG_STATUS = "config.py 로딩 성공"
except Exception as exc:  # config 로딩 실패는 점검 자체를 막지 않는다
    CONFIG_STATUS = f"config.py 로딩 실패(기본 경로 사용): {exc}"

HOME = os.path.expanduser("~")

# du 로 상위 디렉터리를 훑어볼 경로 목록 (존재하는 것만 조회)
SCAN_ROOTS = ["/", "/data", PROJECT_ROOT, HOME, "/var", "/var/log", "/tmp"]

# 흔히 용량을 많이 차지하는 후보 경로 (존재하는 것만 크기 조회)
CANDIDATES = [
    os.path.join(HOME, ".cache"),
    os.path.join(HOME, ".cache", "pip"),
    os.path.join(HOME, ".cache", "huggingface"),
    os.path.join(HOME, ".ollama"),
    "/usr/share/ollama/.ollama",
    os.path.join(PROJECT_ROOT, "venv"),
    os.path.join(PROJECT_ROOT, ".venv"),
    os.path.join(PROJECT_ROOT, "logs"),
    os.path.join(PROJECT_ROOT, "backup"),
    os.path.join(PROJECT_ROOT, "backups"),
    os.path.join(PROJECT_ROOT, "insurance_docs"),
    os.path.join(PROJECT_ROOT, ".git"),
    "/var/lib/mongodb",
    "/var/lib/mysql",
    "/var/lib/docker",
    "/var/log/journal",
    "/var/cache/apt",
]


def run(cmd, timeout=300):
    """명령을 실행하고 표준출력을 문자열로 돌려준다. 오류/시간초과도 문자열로 보고한다."""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return res.stdout.strip() or res.stderr.strip()
    except subprocess.TimeoutExpired:
        return f"[시간초과 {timeout}s] {' '.join(cmd)}"
    except Exception as exc:
        return f"[실행 실패] {' '.join(cmd)}: {exc}"


def top_dirs(path, limit=20):
    """path 바로 아래 디렉터리 크기를 같은 파일시스템 안에서만(-x) 구해 큰 순서 상위 limit 개 반환."""
    out = run(["du", "-xh", "--max-depth=1", path], timeout=600)
    lines = [l for l in out.splitlines() if "\t" in l]
    # du -h 결과를 사람이 읽는 단위 그대로 정렬하기 위해 sort -h 사용
    try:
        sorted_out = subprocess.run(
            ["sort", "-hr"], input="\n".join(lines), capture_output=True, text=True, timeout=60
        ).stdout
    except Exception:
        sorted_out = "\n".join(lines)
    return "\n".join(sorted_out.splitlines()[:limit])


def main():
    print("=== 0. 설정 ===")
    print(CONFIG_STATUS, "| PROJECT_ROOT =", PROJECT_ROOT, "| HOME =", HOME)

    print("\n=== 1. df -h ===")
    print(run(["df", "-h", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs"]))

    print("\n=== 2. 경로별 상위 디렉터리 (du -xh --max-depth=1) ===")
    for root in SCAN_ROOTS:
        if os.path.isdir(root):
            total, used, free = shutil.disk_usage(root)
            print(f"\n--- {root}  (파일시스템 여유 {free / 1024**3:.1f}G / 전체 {total / 1024**3:.1f}G) ---")
            print(top_dirs(root))

    print("\n=== 3. 후보 경로 크기 ===")
    for path in CANDIDATES:
        if os.path.exists(path):
            print(run(["du", "-sh", path], timeout=600))


if __name__ == "__main__":
    main()
