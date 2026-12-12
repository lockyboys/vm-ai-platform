"""KRX 공식 Open API 연결 확인 (2026-12-07, 조회 전용).

왜 필요한가
- 가치 지표의 비교 모집단을 공개·공식 자료로 두기 위해 KRX 공식 Open API 를 쓴다.
- KRX 공식 API 에는 '지수 구성종목' 서비스가 없다. 대신 유가증권 일별매매정보로
  KOSPI 전종목과 시가총액을 받아 '시가총액 상위 200종목'을 뽑을 수 있다.
  이 기준은 공개 자료 + 명시적 규칙이라 근거를 설명할 수 있다.

확인할 것
  ① KRX_AUTH_KEY 가 환경에 있는가(값은 출력하지 않는다)
  ② 유가증권 일별매매정보(stk_bydd_trd) 가 승인되어 호출되는가
  ③ 응답 필드에 종목코드·종목명·종가·시가총액이 있는가, 행 수는 몇인가
  ④ 유가증권 종목기본정보(stk_isu_base_info) 도 승인되어 있는가

주의 (검색으로 확인한 사실)
- 인증키 발급과 '서비스별 이용신청 승인'은 별개다. 두 번째를 빠뜨리면 키가 정상이어도 401 이 온다.
- 전 영업일 장마감(EOD) 자료만 제공하며, 다음 영업일 오전 8시에 갱신된다.
- 하루 호출 한도는 인증키당 10,000회다. 이 스크립트는 2회만 호출한다.

안전 원칙
- 조회만 한다. 쓰기·발송·DB 작업이 없다.
- 키는 AUTH_KEY 헤더에만 싣고, URL·로그·예외 메시지에 넣지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
KEY_NAME = 'KRX_AUTH_KEY'
BASE = 'https://data-dbg.krx.co.kr'
BAS_DD = '20261204'   # 직전 거래일. 당일·휴장일은 빈 응답이 온다.

# .env → 보호 secrets 파일 순서로 키 이름 하나만 환경변수에 올린다(기존 값은 덮지 않는다).
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    if filename == Path(config.SPS_MCP_WORKER_SECRETS_FILE) and KEY_NAME in values:
        os.environ[KEY_NAME] = (values[KEY_NAME] or '').strip()

SERVICES = [
    ('유가증권 일별매매정보', '/svc/apis/sto/stk_bydd_trd'),
    ('유가증권 종목기본정보', '/svc/apis/sto/stk_isu_base_info'),
]


def call(path: str, key: str, bas_dd: str = BAS_DD) -> dict:
    """GET 1회. 키는 헤더에만 싣는다. 실패해도 예외를 밖으로 던지지 않는다."""
    url = f'{BASE}{path}?' + urllib.parse.urlencode(dict(basDd=bas_dd))
    request = urllib.request.Request(url, method='GET', headers={
        'AUTH_KEY': key,
        'Accept': 'application/json',
    })
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return dict(ok=True, status=response.status, data=json.load(response))
    except urllib.error.HTTPError as exc:
        # 401 은 대개 '키는 유효하지만 그 서비스 이용신청이 승인되지 않음'을 뜻한다.
        body = exc.read()[:200].decode('utf-8', 'replace')
        return dict(ok=False, status=exc.code, body=body)
    except Exception as exc:
        return dict(ok=False, error=type(exc).__name__)


def main() -> None:
    key = os.getenv(KEY_NAME, '')
    print(json.dumps(dict(key_present={KEY_NAME: bool(key)}, basDd=BAS_DD, base=BASE,
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))
    if not key:
        print(json.dumps(dict(error=f'{KEY_NAME} 미설정 — secrets.env 에 등록이 필요합니다'),
                         ensure_ascii=False))
        return

    for label, path in SERVICES:
        result = call(path, key)
        if not result['ok']:
            print(json.dumps(dict(service=label, path=path, ok=False,
                                  status=result.get('status'),
                                  detail=result.get('body') or result.get('error')),
                             ensure_ascii=False))
            continue
        data = result['data']
        rows = data.get('OutBlock_1')
        summary = dict(service=label, path=path, ok=True, status=result['status'],
                       top_keys=sorted(data.keys()),
                       rows=len(rows) if isinstance(rows, list) else None)
        if isinstance(rows, list) and rows:
            summary['fields'] = sorted(rows[0].keys())
            summary['sample'] = rows[0]
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
