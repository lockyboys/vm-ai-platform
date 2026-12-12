# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/hero_probe_verify_20261206.py
# Purpose     : crawler_probe MCP 도구를 서비스 재시작 전에 같은 코드 경로로 1회 실검증
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — LuckyBoys 승인(2026-12-06): 삼성화재 보험상품공시 페이지 1회 프로브
# =============================================================================
# 하는 일
# - harness.mcp.tools.crawler_probe_tools.crawler_probe 를 그대로 호출한다 (MCP 도구와 같은 함수, 중복 로직 없음)
# - 먼저 dry_run 결과(실행 계획·준비 상태)를 출력하고, 준비가 되었으면 실제 실행 결과 요약을 출력한다
# - 관찰만 한다: 클릭·입력 없음, 최대 150초. 결과 원본은 crawler/insurer_terms/output/probe/ 에 저장된다
from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT))
from harness.mcp.tools.crawler_probe_tools import crawler_probe  # noqa: E402

TARGET_URL = "https://www.samsungfire.com/vh/page/VH.HPIF0103.do"

plan = crawler_probe(TARGET_URL)  # dry-run (기본값)
print("=== DRY RUN ===")
print(json.dumps(plan, ensure_ascii=False, indent=2))

ready = plan.get("readiness", {})
if not (plan.get("ok") and ready.get("tsx_installed") and ready.get("hero_installed")):
    print("=== 실행 생략: 준비 안 됨 ===")
    sys.exit(1)

res = crawler_probe(TARGET_URL, dry_run=False, execute_confirmed=True, wait_ms=4000, timeout_seconds=140)
report = res.get("report") or {}
summary = {
    "ok": res.get("ok"),
    "error": res.get("error") or report.get("error"),
    "stderr_tail": res.get("stderr_tail"),
    "saved_path": res.get("saved_path"),
    "statusCode": report.get("statusCode"),
    "finalUrl": report.get("finalUrl"),
    "title": report.get("title"),
    "dom": report.get("dom"),
    "rendering": report.get("rendering"),
    "challengeSignals": report.get("challengeSignals"),
    "listApiCandidates": report.get("listApiCandidates"),
    "networkCount": len(report.get("network") or []),
}
print("=== EXECUTE SUMMARY ===")
print(json.dumps(summary, ensure_ascii=False, indent=2))
