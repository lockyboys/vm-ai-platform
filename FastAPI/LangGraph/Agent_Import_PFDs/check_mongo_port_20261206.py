# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/check_mongo_port_20261206.py
# Purpose     : sps-harness 재시작 직후 MongoDB 127.0.0.1:37017 연결 거부 원인 확인 (읽기 전용)
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성
# =============================================================================
# 확인 항목 (아무것도 시작·중지·수정하지 않음, sudo 없음)
#  1) config 가 실제로 쓰는 Mongo URI 의 호스트·포트 (계정·비밀번호는 가림)
#  2) 127.0.0.1 의 37017 / 27017 포트 TCP 연결 가능 여부
#  3) systemctl is-active / is-enabled 로 mongod 계열 서비스 상태
#  4) ss -ltn 으로 현재 열려 있는 mongo 계열 포트
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import config  # noqa: E402  사용자 지침 4: 루트 공통 설정


def tcp_open(host: str, port: int) -> str:
    """TCP 연결만 시도하고 바로 닫는다 (2초 제한)"""
    try:
        with socket.create_connection((host, port), timeout=2):
            return "open"
    except OSError as exc:
        return f"closed ({exc.__class__.__name__}: {exc})"


def run(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (out.stdout + out.stderr).strip()[:1500]
    except Exception as exc:
        return f"ERROR: {exc}"


uri = getattr(config, "MONGO_URI", None) or (config.build_mongo_uri() if hasattr(config, "build_mongo_uri") else None)
masked = re.sub(r"//[^@/]+@", "//***:***@", str(uri)) if uri else None

result = {
    "config_mongo_uri_masked": masked,
    "config_MONGODB_DEFAULT_PORT": getattr(config, "MONGODB_DEFAULT_PORT", None),
    "tcp_127.0.0.1:37017": tcp_open("127.0.0.1", 37017),
    "tcp_127.0.0.1:27017": tcp_open("127.0.0.1", 27017),
    "systemctl": {
        name: {"active": run(["systemctl", "is-active", name]), "enabled": run(["systemctl", "is-enabled", name])}
        for name in ("mongod", "mongodb", "mongod@37017")
    },
    "listening_mongo_like_ports": [
        ln for ln in run(["ss", "-ltn"]).splitlines() if re.search(r":(2701\d|3701\d)\b", ln)
    ],
}
print(json.dumps(result, ensure_ascii=False, indent=2))
