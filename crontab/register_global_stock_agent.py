# crontab/register_global_stock_agent.py
# 한국시간 오전 7시 주식 보고서 작업을 사용자 crontab에 등록한다. 기존 예약과의 충돌을 검사하고 설치 결과를 재조회한다.
"""현재 계정의 기존 예약을 보존하며 주식 보고서 한 건을 등록하고 재조회한다."""
import os
import pwd
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARK = "# sps-global-stock-agent"
# 서버·cron 데몬 시간대가 UTC이거나 KST여도 한국시간 정각에 하루 한 번 실행한다.
# 2026-12-09 LuckyBoys 요청: 폴더명 오타 stack_agent → stock_agent 로 변경(경로만 교체, 동작 동일).
ENTRY = (r'0 * * * * [ "$(TZ=Asia/Seoul date +\%H)" = 07 ] && '
         f'cd {ROOT} && {ROOT}/venv/bin/python {ROOT}/stock_agent/global_stock_agent.py '
         f'>> {ROOT}/logs/global_stock_agent.log 2>&1 {MARK}')


# 현재 계정의 예약 내용을 읽는다. 예약이 없는 경우와 조회 명령 실패를 구분한다.
def current():
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                       env={**os.environ, "LC_ALL": "C"})
    if r.returncode == 0:
        return r.stdout
    if r.returncode == 1 and "no crontab for" in r.stderr:
        return ""
    raise RuntimeError("crontab 조회 실패")


# preview는 추가할 항목을 표시하고 install은 기존 내용을 보존해 등록한 뒤 예약 목록을 재확인한다.
def main():
    # Harness의 input_text로 preview 또는 install을 전달할 수 있다.
    mode = sys.argv[1] if len(sys.argv) == 2 else sys.stdin.readline().strip()
    if mode not in {"preview", "install"}:
        raise SystemExit("preview 또는 install 필요")
    if pwd.getpwuid(os.getuid()).pw_name != "jeaje":
        raise SystemExit("jeaje 계정 필요")
    old = current()
    # 기존 관리 항목 한 줄만 바꾼다. 중복이나 수동 편집 흔적은 그대로 두고 보고한다.
    legacy = ENTRY.replace("/stock_agent/global_stock_agent.py", "/crontab/global_stock_agent.py")
    matches = [line for line in old.splitlines() if not line.lstrip().startswith("#")
               and (MARK in line or "/global_stock_agent.py" in line)]
    if matches == [ENTRY]:
        print("등록 확인", ENTRY)
        return
    if matches == [legacy]:
        updated = "".join(ENTRY + line[len(legacy):] if line.rstrip("\r\n") == legacy else line
                          for line in old.splitlines(keepends=True))
    elif matches:
        raise SystemExit("기존 주식 예약과 충돌")
    else:
        updated = old + ("" if not old or old.endswith("\n") else "\n") + ENTRY + "\n"
    if mode == "preview":
        print("추가 예정", ENTRY)
        return
    if current() != old:
        raise RuntimeError("등록 중 다른 예약 변경 감지")
    subprocess.run(["crontab", "-"], input=updated, text=True, check=True)
    if current() != updated:
        raise RuntimeError("등록 재조회 불일치")
    print("등록 확인", ENTRY)


if __name__ == "__main__":
    main()
