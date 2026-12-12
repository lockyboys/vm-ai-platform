"""common_period() 실패 원인 진단 (2026-12-07, 1회성 조회 전용 도구).

왜 만들었나
- stock_agent/global_stock_agent.py(2026-12-09 stack_agent 에서 폴더명 변경) 의 common_period() 가 2회 검색 후
  "공통 보고기간 미확인" 으로 채점을 보류했다(2026-12-07 19:25 실행).
- 그 함수는 실패 사유를 남기지 않고 `continue` 로 넘어가므로, 세 가지 검증 중
  무엇이 실패했는지 로그만 봐서는 알 수 없다. 그 공백을 메우려고 같은 호출을
  그대로 재현하면서 각 검증 결과를 따로 찍는다.

검증하는 세 조건 (common_period 163~169행과 동일)
  ① record 가 dict 이고 record["evidence"] 가 빈 문자열이 아니다
  ② grounding chunk 중 web.uri 를 가진 것이 하나 이상 있다
  ③ record["period"] 를 날짜로 파싱할 수 있고 그 값이 '오늘' 보다 과거다

안전 원칙
- 원본 함수를 수정하지 않는다. research()·gemini_key() 를 import 해서 그대로 쓴다.
- 질문 문장도 common_period() 와 똑같이 두 차례(기본 / 보강) 사용한다.
- API 키는 출력하지 않는다. 모델 응답 중에서도 진단에 필요한 항목만 찍는다.
- 쓰기·발송·DB 작업을 하지 않는다. 표준출력에 JSON 한 줄씩만 쓴다.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

# global_stock_agent.analyse() 와 같은 순서로 .env 를 먼저 읽는다(기존 환경변수는 덮지 않는다).
load_dotenv(ROOT / '.env', override=False)

from config import SPS_MCP_WORKER_SECRETS_FILE  # noqa: E402
from stock_agent.global_stock_agent import gemini_key, research  # noqa: E402

KST = ZoneInfo('Asia/Seoul')

# common_period() 157~159행의 질문 문장을 그대로 복사했다. 문장을 바꾸면 진단 의미가 없어진다.
BASE_QUESTION = (
    "{today} 현재 한국·미국·일본·대만·홍콩·유럽의 공식 실적 발표를 웹에서 검색하세요. "
    "비교할 수 있는 가장 최근 공통 분기·반기·연간 보고기간 말일을 확인하세요. "
    'JSON 객체로 period(YYYY-MM-DD)와 evidence(공시명·발표일·비교 근거)를 반환하세요.'
)
# common_period() 160행의 2회차 보강 문구.
DETAILS = ("", " 거래소 공시나 기업 IR의 실제 발표일과 실적기간을 찾아 비교하세요.")


def main() -> None:
    from google import genai

    today = datetime.now(KST).date()
    ai = genai.Client(api_key=gemini_key(SPS_MCP_WORKER_SECRETS_FILE))
    # 실제 운영과 같은 모델을 쓴다. 모델이 다르면 응답 형식도 달라져 진단이 어긋난다.
    model = os.getenv('GEMINI_MODEL', 'gemini-2.5-flash')
    print(json.dumps(dict(today=str(today), model=model,
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))

    question = BASE_QUESTION.format(today=today)
    for attempt, detail in enumerate(DETAILS, start=1):
        try:
            record, chunks = research(ai, model, question + detail)
        except Exception as exc:
            # research() 는 grounding 이 없으면 ValueError('검색 근거 없음') 을 던진다.
            # JSON 파싱 실패(json.JSONDecodeError)도 여기로 온다.
            print(json.dumps(dict(attempt=attempt, stage='research',
                                  error_type=type(exc).__name__, error=str(exc)[:200]),
                             ensure_ascii=False))
            continue

        # ① evidence 검증: dict 인지, evidence 가 비어 있지 않은지.
        is_dict = isinstance(record, dict)
        evidence = str((record or {}).get('evidence') or '').strip() if is_dict else ''
        # ② 출처 URL 검증: chunk.web.uri 가 하나라도 있는지.
        uris = [getattr(getattr(chunk, 'web', None), 'uri', None) for chunk in chunks]
        uris = [u for u in uris if u]
        # ③ 보고기간 검증: 파싱 가능한지, 오늘보다 과거인지.
        period_raw = (record or {}).get('period') if is_dict else None
        try:
            parsed = date.fromisoformat(str(period_raw))
            period_ok, period_past = True, parsed < today
        except (TypeError, ValueError):
            period_ok, period_past = False, False

        print(json.dumps(dict(
            attempt=attempt,
            stage='validate',
            record_is_dict=is_dict,
            record_keys=sorted(record.keys()) if is_dict else None,
            check1_evidence_present=bool(evidence),
            evidence_length=len(evidence),
            evidence_head=evidence[:120],          # 공개 공시 설명이라 노출해도 무방하다.
            check2_uri_count=len(uris),
            check2_uri_sample=uris[:3],
            check3_period_raw=period_raw,
            check3_period_parsable=period_ok,
            check3_period_is_past=period_past,
            # common_period() 가 이 시도를 통과시키려면 아래가 모두 True 여야 한다.
            would_pass=bool(evidence) and bool(uris) and period_ok and period_past,
        ), ensure_ascii=False))


if __name__ == '__main__':
    main()
