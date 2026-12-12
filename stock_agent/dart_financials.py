"""DART 주요계정 수집 — 한국 후보 20종목 (2026-12-07, 조회 전용).

무엇을 가져오나
- fnlttSinglAcnt.json(단일회사 주요계정)을 종목마다 1회 호출해 아래 원자료를 받는다.
      매출액 / 영업이익 / 당기순이익 / 자산총계 / 부채총계 / 자본총계
  각 계정은 당기·전기 금액을 함께 주므로 전년동기 증가율(수요·이익 점수)을 계산할 수 있다.
- 이 숫자들이 pick-stocks 스코어카드의 수요 15 · 이익 20 · 재무 15 점 채점 근거가 된다.

보고서 선택
- 분기보고서는 reprt_code 로 고른다: 11013(1분기) 11012(반기) 11014(3분기) 11011(사업보고서).
- 2026년 3분기(11014)를 먼저 시도하고, 자료가 없으면 2025년 사업보고서(11011)로 내려간다.
  어느 보고서를 썼는지 반드시 함께 출력한다. 종목마다 기간이 다르면 비교가 틀리기 때문이다.
- fs_div=CFS(연결)를 기본으로 하고, 연결이 없으면 OFS(별도)로 한 번 더 시도한다.

금융업 주의
- 은행·보험·증권(105560 KB금융, 055550 신한지주, 086790 하나금융지주)은 '매출액' 대신
  '영업수익'을 쓰는 경우가 많다. 계정명을 넓게 받아 매칭하고, 없으면 None(미확인)으로 둔다.
  없는 값을 비슷한 계정으로 바꿔 넣지 않는다.

안전 원칙
- 조회만 한다. 쓰기·발송·DB 작업이 없다.
- DART_API_KEY 는 메모리에만 두고 존재 여부만 출력한다. 값·요청 URL을 찍지 않는다.
- 숫자를 만들어 내지 않는다. 파싱 실패·미제출은 None 과 status 로 남긴다.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
KEY_NAME = 'DART_API_KEY'
DART_BASE = 'https://opendart.fss.or.kr/api'
REQUEST_INTERVAL = 0.3   # DART 호출 간격(초). 과도한 연속 호출을 피한다.

# .env → 보호 secrets 파일 순서로 키 이름 하나만 환경변수에 올린다(기존 값은 덮지 않는다).
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    if not os.getenv(KEY_NAME) and values.get(KEY_NAME):
        os.environ[KEY_NAME] = values[KEY_NAME]

# dart_corp_codes.py 실행으로 확인한 corp_code(2026-12-07). 추측값이 아니라 조회 결과다.
TARGETS = [
    ('005930', '삼성전자', '00126380', False),
    ('000660', 'SK하이닉스', '00164779', False),
    ('373220', 'LG에너지솔루션', '01515323', False),
    ('207940', '삼성바이오로직스', '00877059', False),
    ('005380', '현대차', '00164742', False),
    ('000270', '기아', '00106641', False),
    ('105560', 'KB금융', '00688996', True),
    ('055550', '신한지주', '00382199', True),
    ('012450', '한화에어로스페이스', '00126566', False),
    ('329180', 'HD현대중공업', '01390344', False),
    ('034020', '두산에너빌리티', '00159616', False),
    ('035420', 'NAVER', '00266961', False),
    ('068270', '셀트리온', '00413046', False),
    ('042660', '한화오션', '00111704', False),
    ('267260', 'HD현대일렉트릭', '01205851', False),
    ('010120', 'LS일렉트릭', '00105855', False),
    ('086790', '하나금융지주', '00547583', True),
    ('015760', '한국전력', '00159193', False),
    ('032640', 'LG유플러스', '00231363', False),
    ('271560', '오리온', '01238169', False),
]

# 시도할 (사업연도, 보고서코드) 순서. 앞에서 성공하면 뒤는 시도하지 않는다.
REPORT_PLAN = (('2026', '11014', '2026년 3분기보고서'),
               ('2026', '11012', '2026년 반기보고서'),
               ('2025', '11011', '2025년 사업보고서'))

# 찾을 계정명. DART 는 회사마다 표기가 조금씩 달라 후보를 여러 개 둔다.
WANTED = {
    'revenue': ('매출액', '영업수익', '수익(매출액)'),
    'operating_profit': ('영업이익', '영업이익(손실)'),
    'net_income': ('당기순이익', '당기순이익(손실)', '분기순이익', '반기순이익'),
    'assets': ('자산총계',),
    'liabilities': ('부채총계',),
    'equity': ('자본총계',),
}


def to_number(text):
    """DART 금액 문자열(쉼표·공백·'-')을 정수로 바꾼다. 비어 있으면 None(미확인)."""
    if text is None:
        return None
    cleaned = str(text).replace(',', '').strip()
    if cleaned in ('', '-'):
        return None
    try:
        return int(cleaned)
    except ValueError:
        try:
            return int(float(cleaned))
        except ValueError:
            return None


def call_dart(key: str, corp_code: str, year: str, reprt: str, fs_div: str) -> dict:
    """주요계정 API 를 1회 호출한다. 키가 쿼리에 들어가므로 예외에 URL 을 넣지 않는다."""
    params = dict(crtfc_key=key, corp_code=corp_code, bsns_year=year,
                  reprt_code=reprt, fs_div=fs_div)
    url = f'{DART_BASE}/fnlttSinglAcnt.json?' + urllib.parse.urlencode(params)
    time.sleep(REQUEST_INTERVAL)
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except Exception as exc:
        return {'status': 'EXC', 'message': type(exc).__name__}


def pick(rows: list[dict]) -> dict:
    """응답 목록에서 원하는 계정의 당기·전기 금액을 골라낸다.

    - 분기보고서는 누계(thstrm_add_amount)가 전년동기 비교에 맞다. 없으면 당기금액을 쓴다.
    - 같은 계정명이 여러 번 나오면 먼저 나온 값을 쓴다(연결 기준 대표값).
    """
    found: dict[str, dict] = {}
    for key, names in WANTED.items():
        for row in rows:
            if (row.get('account_nm') or '').strip() not in names:
                continue
            this_value = to_number(row.get('thstrm_add_amount')) or to_number(row.get('thstrm_amount'))
            prev_value = to_number(row.get('frmtrm_add_amount')) or to_number(row.get('frmtrm_amount'))
            found[key] = dict(account_nm=(row.get('account_nm') or '').strip(),
                              this=this_value, prev=prev_value,
                              sj=(row.get('sj_nm') or '').strip())
            break
        else:
            found[key] = dict(account_nm=None, this=None, prev=None, sj=None)
    return found


def main() -> None:
    key = os.getenv(KEY_NAME, '')
    print(json.dumps(dict(key_present={KEY_NAME: bool(key)},
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          note='금액 단위는 원. 분기보고서는 누계 기준.'), ensure_ascii=False))
    if not key:
        print(json.dumps(dict(error='DART_API_KEY 미설정'), ensure_ascii=False))
        return

    for stock, name, corp_code, is_fin in TARGETS:
        used, rows = None, []
        # 연결(CFS) 우선, 없으면 별도(OFS). 보고서는 최신 → 과거 순으로 내려간다.
        for year, reprt, label in REPORT_PLAN:
            for fs_div in ('CFS', 'OFS'):
                data = call_dart(key, corp_code, year, reprt, fs_div)
                if data.get('status') == '000' and data.get('list'):
                    used, rows = dict(label=label, year=year, reprt=reprt, fs_div=fs_div), data['list']
                    break
            if used:
                break
        if not used:
            print(json.dumps(dict(stock_code=stock, name=name, corp_code=corp_code,
                                  status='자료 미확인', detail='3분기·반기·사업보고서 모두 조회 실패'),
                             ensure_ascii=False))
            continue
        print(json.dumps(dict(stock_code=stock, name=name, corp_code=corp_code,
                              financial_sector=is_fin, report=used, accounts=pick(rows)),
                         ensure_ascii=False))


if __name__ == '__main__':
    main()
