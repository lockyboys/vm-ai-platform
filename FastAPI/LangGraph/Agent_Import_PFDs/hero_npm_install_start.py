# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/hero_npm_install_start.py
# Purpose     : hero_npm_install.start() 호출 전용 (실행 도구가 argv 를 SSH 인자로 해석하므로 인자 없는 진입점 분리)
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — 실행 명령(승인 대상): npm install --no-audit --no-fund
# =============================================================================
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hero_npm_install import now_kst_iso, start  # noqa: E402

result = start()
result["checked_at"] = now_kst_iso()
print(json.dumps(result, ensure_ascii=False, indent=2))
