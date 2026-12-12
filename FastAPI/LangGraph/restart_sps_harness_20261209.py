"""2026-12-09 sps-harness.service 재시작 — stack_agent → stock_agent 폴더명 변경(EXECUTION_ROOTS) 반영용.

LuckyBoys 요청: "하네스 재시작은 Claude가 시도" (2026-12-09).
restart_sps_harness_20261206b.py 와 같은 방식을 그대로 쓴다.

왜 바로 restart하지 않고 systemd-run 타이머로 5초 뒤에 하나:
  이 스크립트는 sps-harness MCP 서버가 띄운 자식 프로세스다. 바로 restart하면 서버와 함께
  이 스크립트도 종료되어 결과를 돌려주지 못한다. 그래서 별도 일회성 유닛이 5초 뒤에
  'systemctl restart sps-harness.service'를 실행하게 예약하고, 예약 결과만 즉시 출력한다.
  유닛 이름에 날짜를 붙여 이전 재시작 유닛과 충돌하지 않게 한다.
실행 명령(승인 대상):
  sudo -n systemd-run --on-active=5 --unit=sps-harness-restart-20261209 /usr/bin/systemctl restart sps-harness.service
재시작 후 확인:
  mcp_codex_apps_run_python_source(path="stock_agent/score_korea20_agent.py", dry_run=True) 가
  'Execution is limited …' 오류 없이 계획을 돌려주면 반영된 것이다.
"""
import json
import subprocess

COMMAND = ["sudo", "-n", "systemd-run", "--on-active=5", "--unit=sps-harness-restart-20261209",
           "/usr/bin/systemctl", "restart", "sps-harness.service"]

completed = subprocess.run(COMMAND, capture_output=True, text=True, timeout=20, check=False)
print(json.dumps({"command": COMMAND, "returncode": completed.returncode,
                  "stdout": completed.stdout[-1000:], "stderr": completed.stderr[-1000:]},
                 ensure_ascii=False))
