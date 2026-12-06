"""디스크 남은 용량 확인 (재사용, 읽기 전용) — LuckyBoys 2026-12-06 "12일 사이 서버 상태 확인".

출력: 루트(/), /tmp, 프로젝트 폴더가 있는 디스크의 전체·사용·남은 용량(GB)과 사용률.
11/21 루트 100% 로 pytest 결과 파일 저장이 실패했던 일을 다시 확인하기 위함.
"""
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

for label, path in (("/", "/"), ("/tmp", "/tmp"), ("project", str(ROOT))):
    usage = shutil.disk_usage(path)
    gb = 1024 ** 3
    print(f"{label:8} total={usage.total / gb:7.1f}G used={usage.used / gb:7.1f}G "
          f"free={usage.free / gb:7.1f}G use={usage.used * 100 / usage.total:5.1f}%")
