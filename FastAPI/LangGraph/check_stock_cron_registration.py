# FastAPI/LangGraph/check_stock_cron_registration.py
# 현재 실행 계정의 주식 보고서 크론 등록 여부를 읽기 전용으로 확인한다.
import os
import pwd
import subprocess


# 다른 예약의 내용이나 환경변수는 출력하지 않고 관련 예약 수와 시간 필드만 표시한다.
def main():
    user = pwd.getpwuid(os.getuid()).pw_name
    print("account=" + user)
    if user != "jeaje":
        raise SystemExit("대상 계정 불일치")
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"}, timeout=10)
    if result.returncode and not (result.returncode == 1 and "no crontab for jeaje" in result.stderr):
        raise SystemExit("crontab 조회 실패")
    lines = [line for line in result.stdout.splitlines() if line.strip() and not line.lstrip().startswith("#")
             and ("global_stock_agent.py" in line or "# sps-global-stock-agent" in line)]
    print("active_entries=", len(lines))
    for line in lines:
        print("schedule=", " ".join(line.split()[:5]), "kst_gate=", "Asia/Seoul" in line and "= 07 ]" in line)


if __name__ == "__main__":
    main()
