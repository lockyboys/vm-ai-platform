# -*- coding: utf-8 -*-
"""
diag_repr_lines_20261209.py
===========================
목적(2026-12-09): source_patch 가 특정 줄에서 'patch does not apply' 로 실패해
  해당 줄의 실제 공백·탭·끝 공백을 repr 로 확인하기 위한 읽기 전용 진단 스크립트.
  파일을 고치지 않는다. 표준출력에 (경로, 줄번호, repr) 만 출력한다.
"""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# (상대 경로, 시작 줄, 끝 줄) — 1부터 센다.
TARGETS = [
    ("stock_agent/korea_daily_report_agent.py", 36, 39),
    ("stock_agent/global_stock_agent.py", 3, 11),
]

for rel, start, end in TARGETS:
    lines = (PROJECT_ROOT / rel).read_text(encoding="utf-8").splitlines(keepends=True)
    for no in range(start, end + 1):
        print(rel, no, repr(lines[no - 1]))
