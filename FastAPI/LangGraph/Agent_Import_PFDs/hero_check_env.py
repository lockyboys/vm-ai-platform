# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/hero_check_env.py
# Purpose     : Ulixee Hero 실행 환경(Node·npm·Chrome 의존 라이브러리) 읽기 전용 점검
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성 — crawler_probe MCP 도구 도입 전 환경 확인용
# =============================================================================
# 이 파일은 무엇을 하나요?
# - 서버에 node, npm, npx 가 있는지와 버전을 출력합니다.
# - Hero 가 내려받는 Chrome 이 필요로 하는 대표 리눅스 라이브러리(libnss3 등) 존재 여부를 출력합니다.
# - crawler/insurer_terms/node_modules 설치 여부를 출력합니다.
# - 아무것도 설치·수정하지 않습니다 (sudo·curl·ssh 사용 없음).
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

# 프로젝트 루트(/data/vm_project)를 import 경로에 추가 — 사용자 지침 4: 공통 기능 사용
PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT))
from common.common_function import now_kst_iso  # noqa: E402


def run(cmd: list[str]) -> str:
    """명령을 실행하고 표준출력(실패 시 표준오류)을 최대 300자로 돌려준다. 10초 제한."""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (out.stdout or out.stderr).strip()[:300]
    except Exception as exc:  # 명령이 없거나 시간 초과
        return f"ERROR: {exc}"


def main() -> None:
    result: dict = {"checked_at": now_kst_iso(), "project_root": str(PROJECT_ROOT)}

    # 1) Node 계열 실행 파일 위치와 버전
    for name in ("node", "npm", "npx"):
        path = shutil.which(name)
        result[name] = {"path": path, "version": run([name, "--version"]) if path else None}

    # 2) Chrome 대표 의존 라이브러리 — ldconfig 캐시를 읽기만 한다
    libs = ["libnss3.so", "libatk-1.0.so", "libatk-bridge-2.0.so", "libcups.so", "libdrm.so",
            "libxkbcommon.so", "libgbm.so", "libasound.so", "libpango-1.0.so", "libXcomposite.so"]
    ldconfig = shutil.which("ldconfig") or "/sbin/ldconfig"
    try:
        cache = subprocess.run([ldconfig, "-p"], capture_output=True, text=True, timeout=10).stdout
    except Exception as exc:
        cache = ""
        result["ldconfig_error"] = str(exc)
    result["chrome_libs"] = {lib: (lib in cache) for lib in libs}

    # 3) 크롤러 폴더의 node_modules 설치 여부
    crawler_dir = PROJECT_ROOT / "crawler" / "insurer_terms"
    result["crawler_dir_exists"] = crawler_dir.exists()
    result["node_modules_exists"] = (crawler_dir / "node_modules").exists()

    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
