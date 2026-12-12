# crontab/migrate_stock_agent_path_20261209.py
# 2026-12-09 LuckyBoys 요청: 폴더명 stack_agent → stock_agent 변경에 맞춰 사용자 crontab 의 경로만 교체한다.
"""crontab 의 '/stack_agent/' 경로 문자열을 '/stock_agent/' 로 바꾼다. 다른 내용은 건드리지 않는다.

왜 필요한가
    2026-12-08 register_korea_daily_report_agent.py 가 '0 7 * * * … /stack_agent/korea_daily_report_agent.py'
    를 등록했다. 폴더 이름이 바뀌면 이 줄이 실행 파일을 찾지 못해 07:00 보고서가 실패한다.
    주석 처리된(일시 중지된) global_stock_agent 줄도 재개할 때 같은 문제가 생기므로 함께 바꾼다.
    주석 여부(일시 중지 상태)는 그대로 둔다.

실행 (Harness 의 input_text 로 모드를 넘긴다. argv 허용 목록을 건드리지 않기 위함)
    preview : 바뀔 줄만 '전 → 후' 로 보여 준다. crontab 을 바꾸지 않는다(dry-run).
    apply   : 홈 디렉터리에 백업 파일을 만든 뒤 교체하고, 재조회로 기대값과 일치하는지 확인한다.

안전 원칙 (register_korea_daily_report_agent.py 와 같다)
    - jeaje 계정에서만 실행한다. 다른 계정의 예약을 건드리지 않는다.
    - 교체 직전에 crontab 을 다시 읽어 그 사이 다른 변경이 있었는지 확인한다.
    - 교체 후 재조회해서 기대한 내용과 같지 않으면 실패로 보고한다.
    - 바꿀 줄이 없으면 아무것도 하지 않는다(재실행 안전).
"""
import os
import pwd
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
OLD = "/stack_agent/"   # 옛 폴더 경로 조각
NEW = "/stock_agent/"   # 새 폴더 경로 조각


def current() -> str:
    """현재 계정의 crontab 내용을 읽는다. '예약 없음'과 조회 실패를 구분한다."""
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode == 0:
        return result.stdout
    if result.returncode == 1 and "no crontab for" in result.stderr:
        return ""
    raise RuntimeError("crontab 조회 실패")


def main() -> None:
    mode = sys.stdin.readline().strip()
    if mode not in {"preview", "apply"}:
        raise SystemExit("input_text 로 preview 또는 apply 필요")
    if pwd.getpwuid(os.getuid()).pw_name != "jeaje":
        raise SystemExit("jeaje 계정 필요")

    old = current()
    lines = old.splitlines(keepends=True)
    changed = [(i + 1, line.rstrip("\n"), line.replace(OLD, NEW).rstrip("\n"))
               for i, line in enumerate(lines) if OLD in line]
    print(f"[{mode}] crontab 전체 {len(lines)}줄, 교체 대상 {len(changed)}줄")
    for no, before, after in changed:
        print(f"  {no}행 전: {before}")
        print(f"  {no}행 후: {after}")
    if not changed:
        print("교체할 줄 없음 — 변경하지 않음")
        return
    if mode == "preview":
        print("[preview] crontab 을 바꾸지 않음")
        return

    updated = old.replace(OLD, NEW)
    # 원본 보존: 교체 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 남긴다.
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    backup = Path.home() / f"crontab_backup_{stamp}.txt"
    backup.write_text(old, encoding="utf-8")

    if current() != old:
        raise RuntimeError("교체 중 다른 예약 변경 감지")
    subprocess.run(["crontab", "-"], input=updated, text=True, check=True)
    after = current()
    if after != updated:
        raise RuntimeError("교체 재조회 불일치")
    print("백업:", backup)
    print(f"[apply] 완료: '{OLD}' 잔존 {after.count(OLD)}건, '{NEW}' {after.count(NEW)}건")
    print("--- crontab -l 재조회 (교체한 줄만) ---")
    for line in after.splitlines():
        if NEW in line:
            print(line)


if __name__ == "__main__":
    main()
