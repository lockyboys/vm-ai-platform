# =============================================================================
# File Name   : stock_agent/fix_orch_small_budget_save_20261213.py
# Purpose     : B(소액 선별) 결과를 MongoDB stock_orchestrator_report 문서에도 저장하도록
#               오케스트레이터와 등록 정의를 고치는 1회용 수정 스크립트(사용자 요청 2026-12-13).
#               source_patch 가 'patch does not apply' 로 거부돼 대신 사용한다.
# Author      : Claude
# Created     : 2026-12-13
# 바꾸는 것   : ① stock_orchestrator_agent.py — AgentState 에 small 추가, email_node 가 small 을 상태로 반환,
#                  build_document 에 small_budget 필드 추가.
#               ② register_stock_orchestrator_object_agent.py — small_budget Attribute 정의 1개 추가(24 → 25).
# 동작        : 바꿀 문자열이 파일마다 정확히 1번씩 있을 때만, 원본을 .bak 으로 백업한 뒤 치환하고 다시 확인한다.
#               하나라도 어긋나면 아무 파일도 쓰지 않는다. logs/small_budget_agent/ 파일 저장은 그대로 둔다.
# =============================================================================
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 파일별 (옛 문자열 → 새 문자열). 옛 문자열은 2026-12-13 source_read 로 확인한 그대로다.
EDITS = {
    'stock_orchestrator_agent.py': [
        ("    email_path: str      # 메일용 상세 HTML 파일 경로(프로젝트 기준)",
         "    email_path: str      # 메일용 상세 HTML 파일 경로(프로젝트 기준)\n"
         "    small: dict          # B(소액 선별) 결과 — small_budget_agent.main() 반환값, MongoDB small_budget 필드로 저장"),
        ("    return {'learning': learning, 'email_path': str(path.relative_to(ROOT))}",
         "    return {'learning': learning, 'email_path': str(path.relative_to(ROOT)), 'small': small}"),
        ("                backtest=state.get('backtest') or None, report=state['report'])",
         "                backtest=state.get('backtest') or None, report=state['report'],\n"
         "                small_budget=state.get('small') or None)              # B 결과(2026-12-13 추가)"),
    ],
    'register_stock_orchestrator_object_agent.py': [
        ("    (\"report\", \"텔레그램 발송 본문\", \"bson:string\", None, \"N\", \"N\", \"사람이 읽는 보고서 전문. 발송 본문과 같다.\"),",
         "    (\"small_budget\", \"B 소액 선별 결과\", \"bson:any\", None, \"Y\", \"N\",\n"
         "     \"small_budget_agent.main() 반환값(통과·관찰 종목, 8항목 점수, 하드 제외 사유, 수량 계획). 2026-12-13 추가.\"),\n"
         "    (\"report\", \"텔레그램 발송 본문\", \"bson:string\", None, \"N\", \"N\", \"사람이 읽는 보고서 전문. 발송 본문과 같다.\"),"),
    ],
}


def main() -> dict:
    """모든 파일의 옛 문자열을 먼저 확인하고, 전부 맞을 때만 백업·치환·재확인한다."""
    texts, counts = {}, {}
    for name, pairs in EDITS.items():
        texts[name] = (HERE / name).read_text(encoding='utf-8')
        counts[name] = [texts[name].count(old) for old, _ in pairs]
    if any(c != [1] * len(EDITS[n]) for n, c in counts.items()):     # 하나라도 어긋나면 중단
        result = dict(changed=False, reason='옛 문자열 개수 불일치', counts=counts)
        print(json.dumps(result, ensure_ascii=False))
        return result
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    result = dict(changed=True, files={})
    for name, pairs in EDITS.items():
        path = HERE / name
        text = texts[name]
        for old, new in pairs:
            text = text.replace(old, new)
        backup = path.with_name(f'{name}.{stamp}.bak')
        shutil.copy2(path, backup)                                      # 원본 보존
        path.write_text(text, encoding='utf-8')
        after = path.read_text(encoding='utf-8')
        result['files'][name] = dict(backup=backup.name,
                                     verified=all(after.count(n) == 1 for _, n in pairs))
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
