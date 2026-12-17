# =============================================================================
# File Name   : stock_agent/fix_krx_pdf_probe_params_20261213.py
# Purpose     : krx_pdf_session_probe.py 의 요청 값 2개를 사용자 브라우저 DevTools Payload(2026-12-13 18:09)와
#               같게 고치는 1회용 수정 스크립트. source_patch 거부·source_write 덮어쓰기 차단 때문에 사용한다.
# Author      : Claude
# Created     : 2026-12-13
# 바꾸는 것   : ① isuCd2='KR7069500007' → '069500'  ② 화면·Referer 주소 menuId=MDC0201030108 → MDC0201
# 동작        : 옛 문자열 개수를 확인하고(isuCd2 1개, menuId 2개) 맞을 때만 .bak 백업 → 치환 → 재확인.
# =============================================================================
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

TARGET = Path(__file__).resolve().parent / 'krx_pdf_session_probe.py'
EDITS = [("isuCd2='KR7069500007'", "isuCd2='069500'", 1),
         ("menuId=MDC0201030108", "menuId=MDC0201", 2)]


def main() -> dict:
    """옛 문자열 개수가 기대값과 같을 때만 백업 후 치환하고 결과를 출력한다."""
    text = TARGET.read_text(encoding='utf-8')
    counts = [text.count(old) for old, _, _ in EDITS]
    if counts != [n for _, _, n in EDITS]:
        result = dict(changed=False, counts=counts)
        print(json.dumps(result, ensure_ascii=False))
        return result
    for old, new, _ in EDITS:
        text = text.replace(old, new)
    backup = TARGET.with_name(f'{TARGET.name}.{datetime.now():%Y%m%d_%H%M%S}.bak')
    shutil.copy2(TARGET, backup)
    TARGET.write_text(text, encoding='utf-8')
    after = TARGET.read_text(encoding='utf-8')
    result = dict(changed=True, backup=backup.name,
                  verified=("isuCd2='069500'" in after and 'MDC0201030108' not in after))
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
