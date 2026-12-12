# crontab/register_korea_daily_report_agent.py
# 한국 20종목 채점 보고서 에이전트를 KST 07:00 에 하루 한 번 실행하도록 사용자 crontab 에 등록한다.
"""기존 예약을 보존하며 보고서 한 건을 등록하고, 백업과 재조회로 증빙한다.

왜 이 파일이 따로 있나
    crontab/register_global_stock_agent.py 는 6개 시장 보고서(global_stock_agent)용이고
    그 예약은 2026-12-07 에 사용자가 주석 처리해 멈춰 뒀다. 국내 전용 보고서는
    별개 프로그램이므로 예약도 따로 둔다. 기존 스크립트를 고치지 않는다.

표기 방식 (2026-12-08 사용자 승인)
    CRON_TZ=Asia/Seoul 과 '0 7 * * *' 를 쓴다. 서버 시간대가 UTC 여도 KST 07시에 돈다.
    CRON_TZ 는 그 줄 이후의 모든 예약에 적용되므로, 다른 예약의 해석이 바뀌지 않도록
    반드시 crontab 의 '맨 끝'에 CRON_TZ 와 우리 예약을 붙인다. 중간에 끼워 넣지 않는다.

실행 (Harness 의 input_text 로 모드를 넘긴다. argv 허용 목록을 건드리지 않기 위함)
    preview  : 추가할 줄만 보여 준다. crontab 을 바꾸지 않는다.
    install  : 백업 파일을 만든 뒤 등록하고, 재조회로 일치를 확인한다.

안전 원칙
    - 기존 줄을 지우거나 고치지 않는다. 우리 표식이 붙은 줄이 이미 있으면 그대로 두고 보고한다.
    - 등록 직전에 crontab 을 다시 읽어 그 사이 다른 변경이 있었는지 확인한다.
    - 등록 후 재조회해서 기대한 내용과 같지 않으면 실패로 보고한다.

Change History:
    - 20261208 | CLAUDE | 최초 작성. register_global_stock_agent.py 의 절차를 따르고 백업을 추가.
"""
import os
import pwd
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
KST = ZoneInfo("Asia/Seoul")

# 우리 예약을 식별하는 표식. 이 문자열로만 우리 줄을 찾는다.
MARK = "# sps-korea-daily-report-agent"
# CRON_TZ 는 이후 줄에만 영향을 주므로 맨 끝에 우리 예약과 함께 붙인다.
TZ_LINE = "CRON_TZ=Asia/Seoul"
# 로그는 에이전트의 상태 폴더 아래에 둔다. 폴더는 에이전트가 직접 만들지만 cron 이
# 먼저 돌 수도 있어 이 스크립트가 미리 만들어 둔다.
LOG_DIR = ROOT / "logs" / "korea_daily_report_agent"
# 2026-12-09 LuckyBoys 요청: 폴더명 오타 stack_agent → stock_agent 로 변경(경로만 교체).
ENTRY = (f"0 7 * * * cd {ROOT} && {ROOT}/venv/bin/python "
         f"{ROOT}/stock_agent/korea_daily_report_agent.py "
         f">> {LOG_DIR}/cron.log 2>&1 {MARK}")


def current() -> str:
    """현재 계정의 crontab 내용을 읽는다. '예약 없음'과 조회 실패를 구분한다."""
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode == 0:
        return result.stdout
    if result.returncode == 1 and "no crontab for" in result.stderr:
        return ""
    raise RuntimeError("crontab 조회 실패")


def ours(text: str) -> list[str]:
    """주석이 아닌 줄 중 우리 표식이나 우리 스크립트 경로가 들어간 줄을 찾는다."""
    return [line for line in text.splitlines()
            if not line.lstrip().startswith("#")
            and (MARK in line or "/korea_daily_report_agent.py" in line)]


def main() -> None:
    """preview 는 추가할 줄만 출력하고, install 은 백업 후 등록하고 재조회로 확인한다."""
    mode = sys.argv[1] if len(sys.argv) == 2 else sys.stdin.readline().strip()
    if mode not in {"preview", "install"}:
        raise SystemExit("preview 또는 install 필요")
    # register_global_stock_agent.py 와 같은 계정 조건을 쓴다. 다른 계정의 예약을 건드리지 않는다.
    if pwd.getpwuid(os.getuid()).pw_name != "jeaje":
        raise SystemExit("jeaje 계정 필요")

    old = current()
    matches = ours(old)
    if matches == [ENTRY]:
        # 이미 같은 줄이 등록돼 있으면 아무것도 하지 않는다(재실행 안전).
        print("등록 확인(이미 동일)", ENTRY)
        return
    if matches:
        # 비슷하지만 다른 줄이 있으면 사람이 판단해야 한다. 자동으로 고치지 않는다.
        raise SystemExit(f"기존 국내 보고서 예약과 충돌: {matches}")

    # CRON_TZ 와 예약을 맨 끝에 붙인다. 뒤에 다른 줄이 없으므로 다른 예약 해석이 바뀌지 않는다.
    tail = ("" if not old or old.endswith("\n") else "\n") + TZ_LINE + "\n" + ENTRY + "\n"
    updated = old + tail

    if mode == "preview":
        print("추가 예정 1:", TZ_LINE)
        print("추가 예정 2:", ENTRY)
        print("기존 줄 수:", len(old.splitlines()))
        return

    # 원본 보존: 등록 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 남긴다.
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    backup = Path.home() / f"crontab_backup_{stamp}.txt"
    backup.write_text(old, encoding="utf-8")

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # 등록 직전에 다시 읽어 그 사이 다른 변경이 없었는지 확인한다.
    if current() != old:
        raise RuntimeError("등록 중 다른 예약 변경 감지")
    subprocess.run(["crontab", "-"], input=updated, text=True, check=True)
    # 등록 후 재조회로 기대값과 대조한다(증빙).
    after = current()
    if after != updated:
        raise RuntimeError("등록 재조회 불일치")
    print("백업:", backup)
    print("등록 확인 1:", TZ_LINE)
    print("등록 확인 2:", ENTRY)
    print("--- crontab -l 재조회 ---")
    print(after, end="")


if __name__ == "__main__":
    main()
