# =============================================================================
# File Name   : FastAPI/LangGraph/restart_sps_harness.py
# Purpose     : SPS Harness MCP 서비스(sps-harness.service)를 안전하게 재시작하는 실행 스크립트
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261206 | LuckyBoys | 최초 작성 (systemd-run 기반 분리 cgroup 서비스 재시작)
# =============================================================================
# 이 파일은 무엇을 하나요?
# - sps-harness.service 프로세스 내부에서 직접 systemctl restart를 호출하면 자기 자신이
#   종료(SIGTERM)되면서 재시작 명령이 중간에 끊길 수 있습니다.
# - 이를 방지하기 위해 systemd-run으로 별도의 임시 systemd 유닛(--unit=sps-harness-restart-once)을
#   독립 cgroup으로 띄워 sps-harness.service 재시작을 안전하게 위임합니다.
# 주의: sudo -n 옵션으로 비밀번호 입력 없이 실행되며, 실행 전 MCP 도구 승인 목록을 확인해야 합니다.
"""Schedule a safe detached restart of sps-harness.service via systemd-run."""

import subprocess
import sys


def main() -> int:
    """별도 systemd 임시 유닛으로 sps-harness.service 재시작을 예약하고 결과를 반환한다."""
    # 현재 MCP 서버 cgroup과 분리된 일회성 유닛으로 systemctl restart를 실행하기 위한 명령어 구성
    cmd = [
        "sudo",  # 관리자 권한으로 systemd 제어 명령 실행
        "-n",  # 비대화형(non-interactive) 모드: 비밀번호 프롬프트 없이 sudoers 규칙으로 실행
        "systemd-run",  # 현재 프로세스와 분리된 독립 systemd 일회성(transient) 유닛 생성
        "--collect",  # 작업 완료 후 임시 유닛 상태를 메모리에 남기지 않고 자동 정리
        "--quiet",  # 정상 실행 시 불필요한 표준 출력 억제
        "--unit=sps-harness-restart-once",  # 추적 및 중복 실행 방지를 위한 일회성 유닛 이름 지정
        "systemctl",  # systemd 서비스 관리자 호출
        "restart",  # 서비스 중지 후 재시작 수행
        "sps-harness.service",  # 재시작 대상 SPS Harness MCP 서비스 유닛
    ]

    # 명령 실행 후 표준 출력과 표준 에러를 캡처(실패 시 비정상 종료 코드를 그대로 반환)
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        # stderr 메시지가 있으면 출력하고, 없으면 기본 실패 안내 메시지를 표준 에러로 전달
        sys.stderr.write(completed.stderr or "restart failed\n")
        return completed.returncode

    # 일회성 유닛 등록 및 재시작 예약 성공 안내 출력
    print("Scheduled sps-harness.service restart via systemd-run.")
    return 0


if __name__ == "__main__":
    # 스크립트를 직접 실행할 때 main()의 반환 코드를 프로세스 종료 코드로 전달
    raise SystemExit(main())
