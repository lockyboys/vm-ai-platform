# =============================================================================
# File Name   : stock_agent/fix_orch_b_basis_20261213.py
# Purpose     : stock_orchestrator_agent.py 의 B(소액) 근거 설명 4줄(257~260행)을
#               small_budget_agent.py 실제 계산 방식으로 바꾸는 1회용 수정 스크립트.
#               source_patch 가 모든 파일에서 'patch does not apply' 로 거부돼 대신 사용한다.
# Author      : Claude
# Created     : 2026-12-13
# 동작        : ① 바꿀 줄이 각각 정확히 1번 있는지 확인 ② 원본을 .bak 으로 백업
#               ③ 치환 ④ 다시 읽어 옛 문구 0건·새 문구 1건 확인. 하나라도 어긋나면 아무것도 쓰지 않는다.
# =============================================================================
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

TARGET = Path(__file__).resolve().parent / 'stock_orchestrator_agent.py'   # 수정 대상

# (옛 줄 → 새 줄) — 옛 줄은 2026-12-13 source_read 로 확인한 그대로다.
REPLACEMENTS = [
    ("    # B — 오케스트레이터는 아직 B 를 계산하지 않는다. 예약 작업 대체 메일에서만 Claude 가 스킬로 계산한다.",
     "    # B — 2026-12-13 small_budget_agent.py 로 구현(후보: KRX 유가증권 5천~1만6천원·시총 1,000억원↑·거래대금 10억원↑ 상위 25)."),
    ("    '추세·상대강도': '스킬 기준: 3·6·12개월 수익률 > 지수, 종가가 상승하는 20·50일선 위. 오케스트레이터 미구현(대체 메일에서만 계산).',",
     "    '추세·상대강도': '[63일 상대강도>0(KODEX200 대비), 종가>20일선, 20일선 상승, 종가>50일선, 50일선 상승] 충족 수×4. "
     "스킬의 6·12개월 상대강도는 일봉 70개라 계산 못 함(미확인).',"),
    ("    '진입 품질(신고가 돌파)': '스킬 기준: 수렴 후 돌파·20일 종가 신고가·20일선 눌림목 중 하나를 종가로 확인, 25일 이격도 115 이상이면 최대 5점. 오케스트레이터 미구현.',",
     "    '진입 품질(신고가 돌파)': '20일 종가 신고가 또는 20일선 ±2% 눌림목 반등, 거래량 ≥ 20일 평균이면 15·아니면 10, "
     "25일 이격도 115 이상이면 최대 5.',"),
    ("    '손익비': '스킬 기준: 3 이상 15점, 2.5~3 11점, 2~2.5 7점, 2 미만 하드 제외. 목표가 설정 근거가 필요해 자동 계산·검증 안 함.',",
     "    '손익비': '목표 = 종가 + 20일 박스 높이, 손실 = 2×ATR(20일). 3 이상 15점, 2.5~3 11점, 2~2.5 7점, "
     "2 미만 하드 제외. 목표가 방식은 자체 가정(검증 전).',"),
]


def main() -> dict:
    """확인 → 백업 → 치환 → 재확인 순서로 실행하고 결과를 JSON 으로 출력한다."""
    text = TARGET.read_text(encoding='utf-8')
    counts = [text.count(old) for old, _ in REPLACEMENTS]
    if counts != [1] * len(REPLACEMENTS):                      # 정확히 1번씩이 아니면 중단
        result = dict(changed=False, reason='옛 줄 개수 불일치', counts=counts)
        print(json.dumps(result, ensure_ascii=False))
        return result
    for old, new in REPLACEMENTS:
        text = text.replace(old, new)
    backup = TARGET.with_name(f"{TARGET.name}.{datetime.now():%Y%m%d_%H%M%S}.bak")
    shutil.copy2(TARGET, backup)                               # 원본 보존
    TARGET.write_text(text, encoding='utf-8')
    after = TARGET.read_text(encoding='utf-8')
    ok = all(after.count(o) == 0 and after.count(n) == 1 for o, n in REPLACEMENTS)
    result = dict(changed=True, verified=ok, backup=backup.name, remaining_old='오케스트레이터 미구현' in after)
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
