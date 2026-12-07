"""한국 20종목 일일 채점 보고서 — MongoDB 저장 + 텔레그램 발송 (2026-12-07 신규).

왜 이 파일이 따로 있나
- global_stock_agent.py 의 analyse() 는 6개 시장 공통 보고기간을 Gemini 검색으로 정하는데,
  그 검색이 grounding 없이 돌아와 채점이 보류된다(2026-12-07 규명). 한국 구간만 고쳐도
  공통 보고기간이 실패하면 전체가 보류되므로, 정상 동작 중인 그 파일을 건드리지 않고
  국내 전용 보고서를 따로 둔다(사용자 승인 B2안).
- 채점 로직은 복제하지 않는다. score_korea20.main() 을 그대로 호출해 결과를 받는다.

공통 모듈 사용 (일반지침 4)
- 설정: 루트 config.py
- DB:   common/database.py 의 CommonDatabase.get_collection()
        (MongoClient 를 직접 만들지 않는다. 접속·검증은 공통 모듈에 맡긴다)
- 유틸: common/common_function.py 의 logger, send_telegram_message

처리 순서
  1. score_korea20.main() 으로 20종목 채점 (DART + KIS, LLM 검색 없음)
  2. 사람이 읽는 요약문 생성
  3. MongoDB 저장 (_id = 실행일, 같은 날 재실행 시 덮어씀)
  4. 텔레그램 발송 후 message_id 를 같은 문서에 기록

발송 규칙 (2026-12-07 사용자 승인)
- common/common_function.py 의 send_telegram_message 로 요약문을 보낸다.
- 텔레그램 길이 제한이 있어 3,800자 경계에서 줄 단위로 나눠 보낸다.
- 중복 발송 방지: 같은 날짜 문서에 sent_message_ids 가 이미 있으면 보내지 않는다.
  저장과 발송을 한 문서로 관리하므로 별도 표식 파일이 필요 없다.
- 저장이 실패하면 발송하지 않는다. 발송은 됐는데 기록이 없으면 다음 실행에서
  중복 발송이 되기 때문이다.

실행
  python stack_agent/korea_daily_report.py             # 채점 + 저장 + 발송
  python stack_agent/korea_daily_report.py --preview   # 채점 + 출력만 (저장·발송 없음)

안전 원칙
- 조회, MongoDB 쓰기, 텔레그램 발송만 한다. 주문 기능은 없고 파일을 지우지 않는다.
- 접속 정보·토큰은 config 와 공통 모듈이 읽으며 값을 출력하지 않는다.
- 하드 제외(스킬 2-2)가 적용되지 않았으므로 문서와 요약문에 '선정'이라는 말을 쓰지 않는다.
  'score70_only', '점수 상위 후보'로만 표기한다.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import config  # noqa: E402
from common.common_function import logger, send_telegram_message  # noqa: E402
from common.database import CommonDatabase  # noqa: E402
from stack_agent import score_korea20  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
COLLECTION = 'stock_korea_daily_score'   # 날짜별 채점 결과 1건
PASS_LINE = 70
CHUNK_LIMIT = 3800                       # 텔레그램 1건 길이 여유값


def build_report(results: list[dict], asof: str) -> str:
    """사람이 읽는 요약문을 만든다. 하드 제외 미적용이라 '선정'이라 쓰지 않는다."""
    ordered = sorted(results, key=lambda r: (r['total'], r['price_bonus']), reverse=True)
    top = [r for r in ordered if r['total'] >= PASS_LINE]

    lines = [f'한국 20종목 채점 | {asof} KST',
             f'채점 {len(results)}종목 · 70점 이상 {len(top)}종목',
             '']
    if top:
        lines.append('[70점 이상 — 점수 상위 후보]')
        for rank, row in enumerate(top, start=1):
            lines.append(f"{rank}. {row['name']}({row['stock']}) {row['total']}점 "
                         f"· {int(row['close']):,}원 · 가격점수 {row['price_bonus']}")
            # 0점 항목을 함께 적어야 '왜 통과했는지'와 '무엇이 비었는지'가 바로 보인다.
            zero = [e['항목'] for e in row['evidence'] if e['점수'] == 0]
            if zero:
                lines.append(f"   0점 항목: {', '.join(zero)}")
    else:
        lines.append('[70점 이상 없음]')

    lines.append('')
    lines.append('[상위 5종목 총점]')
    for row in ordered[:5]:
        lines.append(f"- {row['name']} {row['total']}점")

    lines.append('')
    lines.append('※ 하드 제외(계속기업·감사의견·FCF 3년·차환위험) 미적용. '
                 '70점 초과는 점수 상위 후보일 뿐 선정이 아닙니다.')
    lines.append('※ 가치 점수의 비교 모집단은 KODEX200 상위 30종목(업종 중앙값 아님).')
    lines.append('※ 금융지주 3종목은 지표 불일치로 수요·이익·재무를 미확인(0점) 처리했습니다.')
    lines.append('※ 리서치이며 수익 보장이 아닙니다. 주문 기능은 없습니다.')
    return '\n'.join(lines)


def get_collection():
    """공통 모듈을 통해 컬렉션을 얻는다. MongoClient 를 직접 만들지 않는다.

    connect_mariadb=False 가 반드시 필요하다. 기본값(True)이면 생성자가
    database_role='STORY_PLATFORM' 의 MariaDB 설정을 찾다가
    ValueError: Database role is not registered 로 실패한다(2026-12-07 실행에서 확인).
    이 보고서는 MongoDB 만 쓰므로 Mongo 연결만 켠다.
    """
    return CommonDatabase(connect_mariadb=False,
                          connect_mongodb=True).get_collection(COLLECTION)


def already_sent(document_id: str) -> list:
    """오늘 문서에 발송 기록이 있으면 그 message_id 목록을 돌려준다(중복 발송 방지)."""
    existing = get_collection().find_one({'_id': document_id}) or {}
    return list(existing.get('sent_message_ids') or [])


def save_to_mongo(document: dict) -> dict:
    """채점 결과 문서 1건을 upsert 한다. _id 가 실행일이라 같은 날은 덮어쓴다."""
    result = get_collection().replace_one({'_id': document['_id']}, document, upsert=True)
    return dict(db=getattr(config, 'MONGO_DB', '미확인'), collection=COLLECTION,
                matched=result.matched_count, upserted=bool(result.upserted_id),
                document_id=document['_id'])


def split_message(text: str) -> list[str]:
    """줄 경계에서 CHUNK_LIMIT 이하로 나눈다. 한 줄이 한도를 넘으면 그 줄에서 끊는다."""
    chunks, pending = [], text
    while pending:
        if len(pending) <= CHUNK_LIMIT:
            chunks.append(pending)
            break
        cut = pending.rfind('\n', 0, CHUNK_LIMIT)
        if cut <= 0:
            cut = CHUNK_LIMIT
        chunks.append(pending[:cut])
        pending = pending[cut:].lstrip('\n')
    return chunks


def send_report(report: str) -> list:
    """요약문을 텔레그램으로 보내고 message_id 목록을 돌려준다.

    - 응답에 ok=True 와 message_id 가 없으면 실패로 보고 예외를 던진다.
      조용히 성공으로 처리하면 발송되지 않았는데 기록만 남는다.
    """
    sent = []
    for chunk in split_message(report):
        reply = send_telegram_message(chunk)
        message_id = (reply or {}).get('result', {}).get('message_id')
        if (reply or {}).get('ok') is not True or not message_id:
            raise RuntimeError('Telegram 응답 확인 필요')
        sent.append(message_id)
    return sent


def main() -> None:
    parser = argparse.ArgumentParser(description='한국 20종목 채점 보고서(MongoDB 저장 + 텔레그램)')
    parser.add_argument('--preview', action='store_true',
                        help='채점과 출력만 하고 저장·발송을 하지 않는다')
    args = parser.parse_args()

    now = datetime.now(KST)
    document_id = now.date().isoformat()
    logger.info('korea_daily_report 시작 preview=%s', args.preview)

    # score_korea20.main() 이 채점 JSON 을 한 줄씩 찍고 결과 목록을 돌려준다(로직 복제 없음).
    results = score_korea20.main()
    if not results:
        logger.warning('korea_daily_report 채점 결과 0건 — 저장·발송하지 않는다')
        print(json.dumps(dict(saved=False, sent=False, reason='채점 결과 0건'),
                         ensure_ascii=False))
        raise SystemExit(1)

    report = build_report(results, now.strftime('%Y-%m-%d %H:%M:%S'))
    print(report)

    document = dict(
        _id=document_id,
        run_at_kst=now.strftime('%Y-%m-%d %H:%M:%S'),
        pass_line=PASS_LINE,
        scored=len(results),
        score70_only=sum(1 for r in results if r['total'] >= PASS_LINE),
        hard_exclusion_applied=False,          # 스킬 2-2 미적용 사실을 문서에도 남긴다
        selection_status='점수 상위 후보(선정 아님)',
        value_pool='KODEX200 상위 30종목(업종 중앙값 아님)',
        report=report,
        results=results,
    )

    if args.preview:
        logger.info('korea_daily_report preview 모드 — 저장·발송 건너뜀')
        print(json.dumps(dict(preview=True, saved=False, sent=False,
                              reason='--preview 라 저장도 발송도 하지 않음'),
                         ensure_ascii=False))
        return

    # 발송 이력을 먼저 확인한다. 저장으로 문서를 덮어쓰기 전에 읽어야 한다.
    try:
        previous = already_sent(document_id)
    except Exception as exc:
        logger.exception('korea_daily_report 발송 이력 조회 실패')
        print(json.dumps(dict(saved=False, sent=False, error_type=type(exc).__name__,
                              error=str(exc)[:200]), ensure_ascii=False))
        raise SystemExit(1)
    document['sent_message_ids'] = previous   # 이전 기록을 보존한 채로 저장한다

    try:
        saved = save_to_mongo(document)
    except Exception as exc:
        # 저장이 실패하면 발송하지 않는다. 기록 없는 발송은 다음 실행에서 중복이 된다.
        logger.exception('korea_daily_report 저장 실패 — 발송하지 않음')
        print(json.dumps(dict(saved=False, sent=False, error_type=type(exc).__name__,
                              error=str(exc)[:200]), ensure_ascii=False))
        raise SystemExit(1)

    if previous:
        logger.info('korea_daily_report 오늘 이미 발송됨 %s — 재발송하지 않음', previous)
        print(json.dumps(dict(saved=True, sent=False, reason='오늘 이미 발송됨',
                              sent_message_ids=previous, **saved), ensure_ascii=False))
        return

    try:
        sent_ids = send_report(report)
    except Exception as exc:
        logger.exception('korea_daily_report 발송 실패')
        print(json.dumps(dict(saved=True, sent=False, error_type=type(exc).__name__,
                              error=str(exc)[:200], **saved), ensure_ascii=False))
        raise SystemExit(1)

    # 발송에 성공한 message_id 를 같은 문서에 기록해 다음 실행의 중복 발송을 막는다.
    get_collection().update_one({'_id': document_id},
                                {'$set': {'sent_message_ids': sent_ids,
                                          'sent_at_kst': datetime.now(KST)
                                          .strftime('%Y-%m-%d %H:%M:%S')}})
    logger.info('korea_daily_report 발송 완료 %s', sent_ids)
    print(json.dumps(dict(saved=True, sent=True, sent_message_ids=sent_ids, **saved),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
