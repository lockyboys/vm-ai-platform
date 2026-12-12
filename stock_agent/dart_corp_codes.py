"""DART 고유번호(corp_code) 매칭 — 한국 후보 20종목 (2026-12-07, 조회 전용).

왜 필요한가
- DART Open API 는 종목코드(6자리)가 아니라 고유번호 corp_code(8자리)로 조회한다.
- 그 대응표는 corpCode.xml API 가 ZIP 으로 한 번에 내려준다. 종목코드가 빈 비상장 법인이
  많이 섞여 있으므로 상장 종목만 골라 써야 한다.

왜 이 경로인가
- global_stock_agent.py 와 같은 폴더에 두어 주식 관련 코드를 한곳에 모은다.
- 2026-12-07 execution_tools.py 의 EXECUTION_ROOTS 에 stack_agent 를 추가해
  SPS MCP 실행기가 이 폴더의 소스를 직접 실행할 수 있다.
  (2026-12-09 폴더명 오타를 고쳐 stack_agent → stock_agent 로 바꿨다. 허용 목록도 함께 교체.)

안전 원칙
- 조회만 한다. 쓰기·발송·DB 작업이 없다.
- DART_API_KEY 는 메모리에만 두고 존재 여부(True/False)만 출력한다. 값과 요청 URL은 찍지 않는다.
- 찾지 못한 종목은 추측하지 않고 corp_code 를 None(미확인)으로 남긴다.
"""
from __future__ import annotations

import io
import json
import os
import sys
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
KEY_NAME = 'DART_API_KEY'
DART_BASE = 'https://opendart.fss.or.kr/api'

# .env → 보호 secrets 파일 순서로 키 이름 하나만 환경변수에 올린다(기존 값은 덮지 않는다).
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    if not os.getenv(KEY_NAME) and values.get(KEY_NAME):
        os.environ[KEY_NAME] = values[KEY_NAME]

# 2026-12-07 사용자 승인으로 확장한 한국 후보 20종목(global_stock_agent.UNIVERSE 와 같은 목록).
CANDIDATES = [
    ('005930', '삼성전자'), ('000660', 'SK하이닉스'), ('373220', 'LG에너지솔루션'),
    ('207940', '삼성바이오로직스'), ('005380', '현대차'), ('000270', '기아'),
    ('105560', 'KB금융'), ('055550', '신한지주'), ('012450', '한화에어로스페이스'),
    ('329180', 'HD현대중공업'), ('034020', '두산에너빌리티'), ('035420', 'NAVER'),
    ('068270', '셀트리온'), ('042660', '한화오션'), ('267260', 'HD현대일렉트릭'),
    ('010120', 'LS일렉트릭'), ('086790', '하나금융지주'), ('015760', '한국전력'),
    ('032640', 'LG유플러스'), ('271560', '오리온'),
]


def fetch_corp_code_zip(key: str) -> bytes:
    """corpCode.xml API 를 호출해 응답 바이트를 그대로 돌려준다.

    - 정상 응답은 ZIP 이고, 인증키 오류 등은 XML 에러 문서로 온다. 구분은 호출한 쪽에서 한다.
    - 인증키가 쿼리에 들어가므로 예외 메시지에 URL 을 절대 넣지 않는다(예외 타입만 노출).
    """
    url = f'{DART_BASE}/corpCode.xml?' + urllib.parse.urlencode({'crtfc_key': key})
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read()
    except Exception as exc:
        raise RuntimeError(f'DART corpCode 호출 실패: {type(exc).__name__}') from None


def main() -> None:
    key = os.getenv(KEY_NAME, '')
    print(json.dumps(dict(key_present={KEY_NAME: bool(key)},
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))
    if not key:
        print(json.dumps(dict(error='DART_API_KEY 미설정'), ensure_ascii=False))
        return

    payload = fetch_corp_code_zip(key)
    # 정상 응답은 ZIP(PK 로 시작)이다. 아니면 XML 에러이므로 status/message 만 보여 준다.
    if not payload.startswith(b'PK'):
        try:
            root = ElementTree.fromstring(payload.decode('utf-8', 'replace'))
            status = (root.findtext('status') or '').strip()
            message = (root.findtext('message') or '').strip()
        except ElementTree.ParseError:
            status, message = '파싱실패', payload[:120].decode('utf-8', 'replace')
        print(json.dumps(dict(error='ZIP 아님', status=status, message=message),
                         ensure_ascii=False))
        return

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        xml_bytes = archive.read(archive.namelist()[0])
    root = ElementTree.fromstring(xml_bytes)

    # stock_code 가 빈 문자열인 비상장 법인은 건너뛰고 상장 종목만 사전으로 만든다.
    by_stock: dict[str, dict[str, str]] = {}
    total = 0
    for item in root.iter('list'):
        total += 1
        stock = (item.findtext('stock_code') or '').strip()
        if not stock:
            continue
        by_stock[stock] = dict(corp_code=(item.findtext('corp_code') or '').strip(),
                               corp_name=(item.findtext('corp_name') or '').strip())

    print(json.dumps(dict(zip_bytes=len(payload), total_entries=total,
                          listed_entries=len(by_stock)), ensure_ascii=False))

    matched = 0
    for stock, name in CANDIDATES:
        found = by_stock.get(stock)
        if found:
            matched += 1
        # 못 찾으면 corp_code 를 None 으로 남긴다. 비슷한 이름으로 추측하지 않는다.
        print(json.dumps(dict(stock_code=stock, our_name=name,
                              corp_code=found['corp_code'] if found else None,
                              dart_name=found['corp_name'] if found else None),
                         ensure_ascii=False))
    print(json.dumps(dict(requested=len(CANDIDATES), matched=matched), ensure_ascii=False))


if __name__ == '__main__':
    main()
