# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/check_admin_scope_mode_20261206.py
# Purpose     : sps-harness 서비스의 관리자 scope 가드 모드(off/audit/enforce) 읽기 전용 확인
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — crawler_probe 를 관리자 전용으로 막기 전 실제 차단 여부 확인용
# =============================================================================
# 이 스크립트는 sps-harness 서비스가 띄운 자식 프로세스로 실행되므로 서비스의 환경변수를 그대로 물려받는다.
# 값만 출력하고 아무것도 바꾸지 않는다.
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from harness.mcp.scope_guard import ADMIN_SCOPE, ADMIN_TOOL_NAMES, MODE_ENV, get_guard_mode  # noqa: E402

print(json.dumps({
    "env_raw": os.getenv(MODE_ENV),
    "effective_mode": get_guard_mode(),
    "admin_scope": ADMIN_SCOPE,
    "admin_tools": sorted(ADMIN_TOOL_NAMES),
}, ensure_ascii=False, indent=2))
