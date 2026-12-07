"""사용 가능한 Gemini 모델 목록 확인 (2026-12-07, 읽기 전용 진단).

왜 필요한가
- global_stock_agent.py 의 기본 모델 gemini-2.5-flash 는 404(신규 사용자 제공 중단)다.
- 운영 환경변수 GEMINI_MODEL=gemini-3.8-flash 는 호출은 되지만 google_search 도구를
  쓰지 않아 grounding_metadata 가 아예 없다(diag_grounding_shape_20261207.py 결과).
- 그래서 '검색 근거를 실제로 돌려주는 모델'을 모델명 추측 없이 목록에서 확인해야 한다.

안전 원칙
- 모델 목록 조회만 한다. 생성 호출·쓰기·발송이 없다.
- API 키는 출력하지 않는다.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / '.env', override=False)

from config import SPS_MCP_WORKER_SECRETS_FILE  # noqa: E402
from stack_agent.global_stock_agent import gemini_key  # noqa: E402

KST = ZoneInfo('Asia/Seoul')


def main() -> None:
    from google import genai

    ai = genai.Client(api_key=gemini_key(SPS_MCP_WORKER_SECRETS_FILE))
    print(json.dumps(dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))

    rows = []
    for model in ai.models.list():
        actions = list(getattr(model, 'supported_actions', None) or [])
        # 텍스트 생성이 가능한 모델만 고른다. 임베딩·이미지 전용 모델은 제외한다.
        if actions and 'generateContent' not in actions:
            continue
        rows.append(dict(
            name=getattr(model, 'name', None),
            display_name=getattr(model, 'display_name', None),
            supported_actions=actions,
        ))

    # 이름순으로 정렬해 사람이 비교하기 쉽게 만든다.
    for row in sorted(rows, key=lambda r: r['name'] or ''):
        print(json.dumps(row, ensure_ascii=False))
    print(json.dumps(dict(total=len(rows)), ensure_ascii=False))


if __name__ == '__main__':
    main()
