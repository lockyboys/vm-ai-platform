# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/check_crawler_probe_audit_20261206.py
# Purpose     : 관리자 scope 감사 로그에서 crawler_probe 판정 기록만 읽어 출력 (읽기 전용)
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — crawler_probe 관리자 전용 차단이 실제로 동작했는지 증빙
# =============================================================================
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from harness.mcp.scope_guard import AUDIT_LOG_PATH  # noqa: E402  같은 경로를 쓰도록 가드 모듈 값을 그대로 사용

rows = []
if AUDIT_LOG_PATH.exists():
    for line in AUDIT_LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines():
        if '"crawler_probe"' in line:
            rows.append(json.loads(line))
print(json.dumps({"audit_log": str(AUDIT_LOG_PATH), "exists": AUDIT_LOG_PATH.exists(),
                  "crawler_probe_records": rows[-10:]}, ensure_ascii=False, indent=2))
