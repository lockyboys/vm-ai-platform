"""증빙 규칙 반복 실행기 실행용 얇은 진입점 (LuckyBoys 2026-11-21).

왜 따로 있나: SPS Harness MCP 의 실행 도구(mcp_codex_apps_run_python_source)는 FastAPI/LangGraph 아래 파일만 실행한다.
본체는 harness/selffix/evidence_rule_loop.py(일반 지침: harness 소스는 harness 폴더)이고, 여기서는 불러서 main() 만 부른다.
표준입력은 본체와 같다: {"name": "...", "document_keyword": "약관", "dry_run": true|false}
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]          # /data/vm_project
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from harness.selffix.evidence_rule_loop import main  # noqa: E402

if __name__ == "__main__":
    main()
