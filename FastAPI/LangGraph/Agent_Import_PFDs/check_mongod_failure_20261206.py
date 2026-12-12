# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/check_mongod_failure_20261206.py
# Purpose     : mongod.service 가 failed 인 이유 확인 (읽기 전용, sudo 없음)
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성
# =============================================================================
# 읽는 것: systemctl status/show (실패 시각·종료 코드), /etc/mongod.conf 의 net·storage·systemLog 부분,
#          mongod 로그 파일 끝 40줄(권한이 있으면), 데이터 폴더 디스크 여유
# 시작·중지·수정은 하지 않는다.
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path


def run(cmd: list[str], limit: int = 4000) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return (out.stdout + out.stderr).strip()[-limit:]
    except Exception as exc:
        return f"ERROR: {exc}"


def tail(path: Path, n: int = 40) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])[-6000:]
    except Exception as exc:
        return f"읽기 실패: {exc}"


conf_path = Path("/etc/mongod.conf")
conf_text = conf_path.read_text(encoding="utf-8", errors="replace") if conf_path.exists() else ""
log_match = re.search(r"path:\s*(\S+\.log)", conf_text)
db_match = re.search(r"dbPath:\s*(\S+)", conf_text)
log_path = Path(log_match.group(1)) if log_match else Path("/var/log/mongodb/mongod.log")
db_path = Path(db_match.group(1)) if db_match else Path("/var/lib/mongodb")

result = {
    "show": run(["systemctl", "show", "mongod", "-p", "ActiveState,SubState,Result,ExecMainStatus,"
                 "ExecMainExitTimestamp,ActiveEnterTimestamp,InactiveEnterTimestamp,NRestarts"]),
    "status": run(["systemctl", "status", "mongod", "--no-pager", "-n", "25"]),
    "mongod_conf": conf_text[:2000] or "없음",
    "log_path": str(log_path),
    "log_tail": tail(log_path),
    "db_path": str(db_path),
    "disk_free_gb": round(shutil.disk_usage(db_path).free / 1e9, 2) if db_path.exists() else "dbPath 없음",
}
print(json.dumps(result, ensure_ascii=False, indent=2))
