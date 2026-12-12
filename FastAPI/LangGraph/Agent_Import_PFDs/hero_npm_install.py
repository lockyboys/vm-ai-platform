# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/hero_npm_install.py
# Purpose     : crawler/insurer_terms 에 Ulixee Hero(npm 패키지 + 전용 Chrome) 설치 — 백그라운드 실행/상태 조회
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — LuckyBoys 승인(2026-12-06): npm install 실행
# =============================================================================
# 사용법 (mcp_codex_apps_run_python_source 의 argv 로 전달)
#   start  : `npm install` 을 백그라운드로 시작하고 즉시 돌아온다 (pid·로그 경로 출력)
#   status : 실행 중인지, 로그 마지막 부분, node_modules 설치 결과를 출력한다
#
# 왜 백그라운드인가?
#   Chrome(약 150MB) 다운로드로 2분30초를 넘길 수 있다. 사용자 지침(2분30초 무응답 시 중단)을 지키려고
#   시작만 하고 바로 돌아온 뒤, status 로 진행 상황을 확인한다.
#
# 실행 명령(승인 대상): npm install   (cwd=/data/vm_project/crawler/insurer_terms, sudo·curl·ssh 없음)
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT))
from common.common_function import now_kst_iso  # noqa: E402  사용자 지침 4: 공통 기능

CRAWLER_DIR = PROJECT_ROOT / "crawler" / "insurer_terms"
LOG_DIR = CRAWLER_DIR / "output"
LOG_FILE = LOG_DIR / "npm_install.log"
PID_FILE = LOG_DIR / "npm_install.pid"
COMMAND = ["npm", "install", "--no-audit", "--no-fund"]


def _alive(pid: int) -> bool:
    """프로세스가 살아 있는지 (신호 0 으로 확인, 종료시키지 않음)"""
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def start() -> dict:
    """npm install 을 새 세션으로 띄우고 바로 돌아온다. 이미 실행 중이면 다시 띄우지 않는다."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if PID_FILE.exists() and _alive(int(PID_FILE.read_text().strip() or 0)):
        return {"started": False, "reason": "이미 실행 중", "pid": int(PID_FILE.read_text())}
    log = open(LOG_FILE, "w", encoding="utf-8")
    log.write(f"[{now_kst_iso()}] START {' '.join(COMMAND)} (cwd={CRAWLER_DIR})\n")
    log.flush()
    proc = subprocess.Popen(COMMAND, cwd=CRAWLER_DIR, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)  # MCP 서버 재시작과 무관하게 계속 진행
    PID_FILE.write_text(str(proc.pid))
    return {"started": True, "pid": proc.pid, "log": str(LOG_FILE.relative_to(PROJECT_ROOT))}


def status() -> dict:
    """실행 여부, 로그 끝 3000자, 설치 결과(tsx·hero 존재) 확인"""
    pid = int(PID_FILE.read_text().strip()) if PID_FILE.exists() else None
    tail = LOG_FILE.read_text(encoding="utf-8", errors="replace")[-3000:] if LOG_FILE.exists() else ""
    nm = CRAWLER_DIR / "node_modules"
    return {
        "pid": pid,
        "running": bool(pid and _alive(pid)),
        "tsx_installed": (nm / ".bin" / "tsx").exists(),
        "hero_installed": (nm / "@ulixee" / "hero-playground").exists(),
        "log_tail": tail,
    }


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action not in ("start", "status"):
        print(json.dumps({"error": "인자는 start 또는 status 만 허용합니다"}, ensure_ascii=False))
        sys.exit(2)
    result = start() if action == "start" else status()
    result["checked_at"] = now_kst_iso()
    print(json.dumps(result, ensure_ascii=False, indent=2))
