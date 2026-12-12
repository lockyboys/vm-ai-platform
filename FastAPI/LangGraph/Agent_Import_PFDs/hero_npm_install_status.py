# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/hero_npm_install_status.py
# Purpose     : hero_npm_install.status() 호출 전용 — npm install 진행 상황 읽기 (아무것도 실행·수정하지 않음)
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성
# =============================================================================
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hero_npm_install import now_kst_iso, status  # noqa: E402

result = status()
result["checked_at"] = now_kst_iso()
print(json.dumps(result, ensure_ascii=False, indent=2))
