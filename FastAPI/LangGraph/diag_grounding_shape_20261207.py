"""research() 의 "검색 근거 없음" 원인 진단 — 모델별 grounding 응답 구조 비교 (2026-12-07).

앞선 진단에서 확인된 것
- common_period() 가 실패한 이유는 research() 가 두 번 모두 ValueError("검색 근거 없음") 을
  던졌기 때문이다(diag_common_period_20261207.py 실행 결과).
- research() 는 global_stock_agent.py 146행에서 다음을 요구한다.
      if not chunks or not meta.grounding_supports: raise ValueError("검색 근거 없음")
  즉 ① grounding_chunks 가 비어 있지 않고 ② grounding_supports 도 비어 있지 않아야 한다.
- 운영 모델이 GEMINI_MODEL=gemini-3.8-flash 로 지정돼 있다. 코드 기본값은 gemini-2.5-flash 다.

이 스크립트가 확인하는 것
- 같은 질문·같은 도구(google_search)로 두 모델을 각각 호출해, 응답에서 아래를 그대로 센다.
      grounding_metadata 존재 / grounding_chunks 개수 / grounding_supports 개수
      web_search_queries(모델이 실제로 검색했는지) / 응답 본문 앞부분
- 이로써 '모델 버전 차이로 grounding_supports 가 비어 오는 것'인지, '아예 검색을 안 한 것'인지
  구분할 수 있다. 둘은 고쳐야 할 곳이 다르다(검증 완화 vs 프롬프트·도구 설정).

안전 원칙
- 원본 코드를 수정하지 않는다. 읽기 전용 진단이며 쓰기·발송·DB 작업이 없다.
- API 키는 출력하지 않는다. 응답 본문도 앞 200자만 찍는다.
- 모델 이름은 코드에 고정하지 않고 아래 MODELS 에 모아 둔다.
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
from stock_agent.global_stock_agent import gemini_key  # noqa: E402

KST = ZoneInfo('Asia/Seoul')

# 비교할 모델(2026-12-07 2차: 실제로 google_search 를 호출하는 모델을 찾는다).
# 1차 결과: gemini-3.8-flash 는 grounding_metadata 자체가 없었고(검색 미수행),
#           gemini-2.5-flash 는 404(신규 사용자 제공 중단)였다.
# 아래 두 모델은 diag_list_models_20261207.py 로 확인한 실재 모델명이다(추측 아님).
MODELS = ('gemini-flash-latest', 'gemini-3.5-flash')

# common_period() 가 쓰는 질문을 그대로 사용한다. 질문을 바꾸면 비교 의미가 없어진다.
QUESTION = (
    "{today} 현재 한국·미국·일본·대만·홍콩·유럽의 공식 실적 발표를 웹에서 검색하세요. "
    "비교할 수 있는 가장 최근 공통 분기·반기·연간 보고기간 말일을 확인하세요. "
    'JSON 객체로 period(YYYY-MM-DD)와 evidence(공시명·발표일·비교 근거)를 반환하세요.'
)


def count(value) -> int:
    """None 이거나 길이를 셀 수 없으면 0 으로 본다(코드의 falsy 판정과 같은 결과)."""
    try:
        return len(list(value or []))
    except TypeError:
        return 0


def main() -> None:
    from google import genai
    from google.genai import types

    today = datetime.now(KST).date()
    ai = genai.Client(api_key=gemini_key(SPS_MCP_WORKER_SECRETS_FILE))
    question = QUESTION.format(today=today)
    print(json.dumps(dict(today=str(today), models=list(MODELS),
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))

    for model in MODELS:
        try:
            # research() 와 똑같은 도구 설정(google_search)으로 호출한다.
            response = ai.models.generate_content(
                model=model, contents=question,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())]),
            )
        except Exception as exc:
            print(json.dumps(dict(model=model, stage='call',
                                  error_type=type(exc).__name__, error=str(exc)[:200]),
                             ensure_ascii=False))
            continue

        candidate = next(iter(response.candidates or []), None)
        meta = getattr(candidate, 'grounding_metadata', None)
        chunks = getattr(meta, 'grounding_chunks', None) if meta else None
        supports = getattr(meta, 'grounding_supports', None) if meta else None
        queries = getattr(meta, 'web_search_queries', None) if meta else None
        body = (response.text or '').strip()

        print(json.dumps(dict(
            model=model,
            stage='inspect',
            has_candidate=candidate is not None,
            has_grounding_metadata=meta is not None,
            chunk_count=count(chunks),              # research() 조건 ①
            support_count=count(supports),          # research() 조건 ②
            search_query_count=count(queries),      # 모델이 실제로 검색했는지
            search_query_sample=list(queries or [])[:3],
            # research() 가 이 응답을 통과시키려면 chunk_count>0 이고 support_count>0 이어야 한다.
            would_pass_research=count(chunks) > 0 and count(supports) > 0,
            body_head=body[:200],
        ), ensure_ascii=False))


if __name__ == '__main__':
    main()
