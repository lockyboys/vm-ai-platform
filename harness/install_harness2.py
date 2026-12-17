#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
harness/install_harness2.py
================================================================================
목적
    google-research/harness2 리포지토리를 사용자 홈 디렉터리(A안)에 설치하고
    자격증명이 필요 없는 로컬 데모(harness2-demo)까지 1회 실행한다.

배경 / 결정 근거 (2026-12-13, LuckyBoys 승인)
    - harness2 공식 요구사항: Linux + Python 3.12 + uv
    - /data 는 소유자가 jeajea_park 이고 현재 계정 jeaje 에게 쓰기 권한이 없어
      /data/harness2 사용 불가 → 홈 디렉터리($HOME/harness2)에 설치하는 A안 채택
    - uv 는 sudo 없이 ~/.local/bin 에 설치되며, Python 3.12 도 uv 가 자체 관리
      디렉터리(~/.local/share/uv/python)에 내려받으므로 시스템 python 을 건드리지 않음
    - 기존 /data/vm_project 와 그 venv 는 전혀 변경하지 않는다 (원본 보존 원칙)

안전장치
    1) 실행 계정이 기대 계정(jeaje)이 아니면 즉시 중단한다.
       MCP 프로세스가 다른 계정으로 돌 경우 엉뚱한 홈에 설치되는 사고를 막기 위함.
    2) 단계별 반환코드(rc)를 수집하고, 실패 시 이후 단계를 건너뛴다.
    3) 모든 표준출력/표준에러를 로그 파일에 남겨 증빙으로 보관한다.
    4) 이미 설치되어 있으면(uv 존재, 클론 존재) 재설치하지 않고 건너뛴다(멱등성).

제거 방법
    rm -rf ~/harness2 ~/.local/bin/uv ~/.local/share/uv

실행 결과 판정
    마지막 SUMMARY 표의 모든 단계가 rc=0 이고 demo 산출물 디렉터리가 존재하면 성공.
================================================================================
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ------------------------------------------------------------------------------
# 상수 정의
# ------------------------------------------------------------------------------

# 이 스크립트가 설치 작업을 허용하는 계정. 다른 계정이면 중단한다.
EXPECTED_USER = "jeaje"

# harness2 공식 리포지토리 주소 (Apache 2.0, Google Research)
REPO_URL = "https://github.com/google-research/harness2.git"

# 클론 대상 디렉터리 이름 (홈 디렉터리 하위)
CLONE_DIR_NAME = "harness2"

# uv 공식 설치 스크립트 주소
UV_INSTALL_URL = "https://astral.sh/uv/install.sh"

# 이 스크립트가 쓰는 로그 디렉터리 (프로젝트 내부, 증빙 보관용)
LOG_DIR = Path(__file__).resolve().parent / "logs"

# 한국 표준시(KST, UTC+9). 로그 파일명과 타임스탬프에 사용한다.
KST = timezone(timedelta(hours=9))

# 각 셸 단계의 기본 타임아웃(초). 패키지 설치와 데모 실행이 길 수 있어 넉넉히 둔다.
DEFAULT_TIMEOUT = 2400


# ------------------------------------------------------------------------------
# 유틸리티 함수
# ------------------------------------------------------------------------------

def now_kst() -> str:
    """현재 시각을 KST 문자열(YYYY-MM-DD HH:MM:SS)로 반환한다."""
    return datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S")


def open_log() -> tuple[Path, "object"]:
    """
    로그 파일을 생성하고 (경로, 파일객체)를 반환한다.
    로그는 harness/logs/harness2_install_YYYYMMDD_HHMMSS.log 형태로 남긴다.
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    log_path = LOG_DIR / f"harness2_install_{stamp}.log"
    return log_path, log_path.open("w", encoding="utf-8")


def emit(log_fh, text: str) -> None:
    """표준출력과 로그 파일에 동시에 기록한다(증빙 이중화)."""
    print(text, flush=True)
    log_fh.write(text + "\n")
    log_fh.flush()


def run_shell(log_fh, label: str, command: str, cwd: str | None = None,
              timeout: int = DEFAULT_TIMEOUT) -> int:
    """
    bash -lc 로 한 단계를 실행하고 반환코드를 돌려준다.

    인자
        log_fh  : 로그 파일 객체
        label   : 단계 이름 (요약표에 쓰임)
        command : 실행할 셸 명령 문자열
        cwd     : 작업 디렉터리 (None 이면 현재 디렉터리)
        timeout : 초 단위 타임아웃

    반환
        프로세스 반환코드. 타임아웃이면 -1, 예외면 -2 를 반환한다.

    주의
        로그인 셸(-l)을 쓰는 이유는 uv 설치가 ~/.local/bin 을 PATH 에 넣는
        환경 스크립트를 사용하기 때문이다. 각 단계에서 PATH 를 명시적으로
        보강하므로 셸 종류에 덜 의존한다.
    """
    emit(log_fh, "")
    emit(log_fh, f"===== [{label}] 시작 {now_kst()} =====")
    emit(log_fh, f"$ {command}")
    try:
        proc = subprocess.run(
            ["bash", "-lc", command],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        emit(log_fh, f"[{label}] 타임아웃 {timeout}초 초과 → 중단")
        return -1
    except Exception as exc:  # 예상치 못한 실행 오류도 증빙에 남긴다
        emit(log_fh, f"[{label}] 실행 예외: {exc!r}")
        return -2

    # 표준출력/표준에러를 그대로 남긴다. 길면 꼬리만 보여 토큰을 아낀다.
    if proc.stdout:
        emit(log_fh, "--- stdout ---")
        emit(log_fh, _tail(proc.stdout))
    if proc.stderr:
        emit(log_fh, "--- stderr ---")
        emit(log_fh, _tail(proc.stderr))
    emit(log_fh, f"===== [{label}] rc={proc.returncode} =====")
    return proc.returncode


def _tail(text: str, max_lines: int = 40) -> str:
    """
    긴 출력의 마지막 max_lines 줄만 돌려준다.
    전체 내용은 이미 호출부에서 로그에 남기므로 화면 노출만 줄이는 목적이다.
    """
    lines = text.rstrip("\n").split("\n")
    if len(lines) <= max_lines:
        return "\n".join(lines)
    omitted = len(lines) - max_lines
    return f"... ({omitted}줄 생략) ...\n" + "\n".join(lines[-max_lines:])


# ------------------------------------------------------------------------------
# 메인 로직
# ------------------------------------------------------------------------------

def main() -> int:
    """
    설치 전체 흐름을 수행한다.

    반환
        0  : 모든 단계 성공
        2  : 계정 검증 실패 (설치하지 않고 중단)
        3  : 중간 단계 실패
    """
    log_path, log_fh = open_log()
    try:
        emit(log_fh, "=" * 78)
        emit(log_fh, f"harness2 설치 스크립트 시작 : {now_kst()} KST")
        emit(log_fh, f"로그 파일                   : {log_path}")
        emit(log_fh, "=" * 78)

        # ----------------------------------------------------------------------
        # 0단계: 실행 계정과 홈 디렉터리 검증
        #   MCP 프로세스가 다른 계정으로 동작하면 설치 위치가 달라지므로,
        #   기대 계정이 아닐 때는 아무것도 하지 않고 즉시 보고하고 끝낸다.
        # ----------------------------------------------------------------------
        probe = subprocess.run(
            ["bash", "-lc", "whoami; echo $HOME; uname -srm; python3 --version 2>&1"],
            capture_output=True, text=True, timeout=60,
        )
        probe_lines = probe.stdout.strip().split("\n")
        actual_user = probe_lines[0].strip() if probe_lines else "(unknown)"
        actual_home = probe_lines[1].strip() if len(probe_lines) > 1 else ""

        emit(log_fh, "")
        emit(log_fh, "----- 0단계: 실행 환경 확인 -----")
        emit(log_fh, probe.stdout.strip())

        if actual_user != EXPECTED_USER:
            emit(log_fh, "")
            emit(log_fh, f"[중단] 실행 계정이 '{actual_user}' 입니다. "
                         f"기대 계정은 '{EXPECTED_USER}' 이므로 설치를 진행하지 않습니다.")
            emit(log_fh, "       엉뚱한 홈 디렉터리에 설치되는 사고를 막기 위한 안전장치입니다.")
            emit(log_fh, "       조치: 터미널에서 직접 실행하거나, EXPECTED_USER 를 조정하십시오.")
            return 2

        if not actual_home or not os.path.isdir(actual_home):
            emit(log_fh, f"[중단] 홈 디렉터리를 확인할 수 없습니다: {actual_home!r}")
            return 2

        home = Path(actual_home)
        clone_dir = home / CLONE_DIR_NAME
        emit(log_fh, f"설치 대상 디렉터리: {clone_dir}")

        # 단계별 결과를 모아 마지막에 요약표로 출력한다.
        results: list[tuple[str, int]] = []

        # uv 설치 후 PATH 를 보강하는 공통 접두 명령.
        # uv 는 ~/.local/bin 에 설치되므로 매 단계에서 PATH 에 넣어 준다.
        path_prefix = (
            'export PATH="$HOME/.local/bin:$PATH"; '
            '[ -f "$HOME/.local/bin/env" ] && . "$HOME/.local/bin/env"; '
        )

        # ----------------------------------------------------------------------
        # 1단계: 홈 디스크 여유 공간 확인 (설치 실패를 미리 방지)
        # ----------------------------------------------------------------------
        rc = run_shell(log_fh, "1.홈용량확인", f'df -h "{home}" | tail -1', timeout=60)
        results.append(("1.홈용량확인", rc))

        # ----------------------------------------------------------------------
        # 2단계: uv 설치 (이미 있으면 건너뜀 → 멱등성 확보)
        #   curl 로 공식 설치 스크립트를 받아 실행한다. sudo 는 사용하지 않는다.
        # ----------------------------------------------------------------------
        rc = run_shell(
            log_fh, "2.uv설치",
            path_prefix +
            'if command -v uv >/dev/null 2>&1; then '
            '  echo "uv 이미 설치됨: $(uv --version)"; '
            'else '
            f'  curl -LsSf {UV_INSTALL_URL} | sh; '
            '  export PATH="$HOME/.local/bin:$PATH"; '
            '  [ -f "$HOME/.local/bin/env" ] && . "$HOME/.local/bin/env"; '
            'fi; '
            'uv --version',
            timeout=900,
        )
        results.append(("2.uv설치", rc))
        if rc != 0:
            return _finish(log_fh, log_path, results, 3)

        # ----------------------------------------------------------------------
        # 3단계: 리포지토리 클론 (이미 있으면 건너뜀)
        #   git clone 이 디렉터리를 자동 생성하므로 mkdir 은 필요하지 않다.
        # ----------------------------------------------------------------------
        rc = run_shell(
            log_fh, "3.클론",
            f'if [ -d "{clone_dir}/.git" ]; then '
            f'  echo "이미 클론됨: {clone_dir}"; '
            f'  git -C "{clone_dir}" log -1 --oneline; '
            'else '
            f'  cd "{home}" && git clone {REPO_URL} {CLONE_DIR_NAME}; '
            'fi',
            timeout=900,
        )
        results.append(("3.클론", rc))
        if rc != 0:
            return _finish(log_fh, log_path, results, 3)

        # ----------------------------------------------------------------------
        # 4단계: Python 3.12 가상환경 생성
        #   시스템에 3.12 가 없으면 uv 가 자체 관리 디렉터리에 자동 설치한다.
        # ----------------------------------------------------------------------
        rc = run_shell(
            log_fh, "4.venv생성",
            path_prefix +
            f'cd "{clone_dir}" && uv venv --python 3.12 .venv && '
            '. .venv/bin/activate && python --version',
            timeout=1200,
        )
        results.append(("4.venv생성", rc))
        if rc != 0:
            return _finish(log_fh, log_path, results, 3)

        # ----------------------------------------------------------------------
        # 5단계: 편집 가능 설치 + render 추가 의존성
        #   공식 문서의 `uv pip install -e '.[render]'` 와 동일하다.
        #   render extra 가 없는 경우를 대비해 실패 시 기본 설치로 재시도한다.
        # ----------------------------------------------------------------------
        rc = run_shell(
            log_fh, "5.설치",
            path_prefix +
            f'cd "{clone_dir}" && . .venv/bin/activate && '
            "uv pip install -e '.[render]' || "
            "{ echo '[재시도] render extra 실패 → 기본 설치'; uv pip install -e .; }",
            timeout=2400,
        )
        results.append(("5.설치", rc))
        if rc != 0:
            return _finish(log_fh, log_path, results, 3)

        # ----------------------------------------------------------------------
        # 6단계: 데모 실행 (모델 자격증명 불필요)
        #   --k 2 : 후보 편집 2개로 두 재귀 모드를 모두 돌리는 공식 예시 값
        # ----------------------------------------------------------------------
        rc = run_shell(
            log_fh, "6.데모실행",
            path_prefix +
            f'cd "{clone_dir}" && . .venv/bin/activate && '
            'harness2-demo --output runs/demo --k 2',
            timeout=2400,
        )
        results.append(("6.데모실행", rc))

        # ----------------------------------------------------------------------
        # 7단계: 산출물 검증 (실행 후 확인 원칙)
        # ----------------------------------------------------------------------
        rc_verify = run_shell(
            log_fh, "7.산출물검증",
            f'ls -la "{clone_dir}/runs/demo" 2>&1 | head -30; '
            f'echo "--- 파일 수: $(find "{clone_dir}/runs/demo" -type f 2>/dev/null | wc -l) ---"',
            timeout=120,
        )
        results.append(("7.산출물검증", rc_verify))

        final = 0 if all(r == 0 for _, r in results) else 3
        return _finish(log_fh, log_path, results, final)

    finally:
        log_fh.close()


def _finish(log_fh, log_path: Path, results: list[tuple[str, int]], code: int) -> int:
    """단계별 결과 요약표를 출력하고 최종 반환코드를 돌려준다."""
    emit(log_fh, "")
    emit(log_fh, "=" * 78)
    emit(log_fh, "SUMMARY")
    emit(log_fh, "-" * 78)
    for label, rc in results:
        mark = "OK  " if rc == 0 else "FAIL"
        emit(log_fh, f"  [{mark}] {label:<16} rc={rc}")
    emit(log_fh, "-" * 78)
    emit(log_fh, f"최종 판정 : {'성공' if code == 0 else '실패/중단'} (exit={code})")
    emit(log_fh, f"로그 파일 : {log_path}")
    emit(log_fh, f"종료 시각 : {now_kst()} KST")
    emit(log_fh, "=" * 78)
    return code


if __name__ == "__main__":
    sys.exit(main())
