"""탐색기 작업 폴더의 최신 파일 보기 (재사용, 읽기 전용) — LuckyBoys 2026-11-22.

입력(표준입력 JSON): {"name": "meritz", "pattern": "failprobe_*.json", "max_chars": 3000}
출력: 가장 최근 파일 이름과 내용 앞 max_chars 글자(토큰 절약). 파일은 바꾸지 않는다.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent / "Agent_Import_PFDs"))

import profile_autodiscover as explorer  # noqa: E402 - 작업 폴더 위치(config 기반) 재사용


def main() -> int:
    request = json.loads(sys.stdin.read() or "{}")
    name, pattern = request.get("name") or "meritz", request.get("pattern") or "failprobe_*.json"
    max_chars = int(request.get("max_chars") or 3000)
    if "/" in pattern or ".." in pattern:
        print("ERROR: pattern must be a file name pattern")
        return 1
    files = sorted(explorer._work_dir(name).glob(pattern))
    if not files:
        print("NO_FILE")
        return 1
    print(f"file={files[-1].name}")
    print(files[-1].read_text(encoding="utf-8")[:max_chars])
    return 0


if __name__ == "__main__":
    sys.exit(main())
