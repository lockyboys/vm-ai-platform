"""DART 상장 종목 4,024건의 구성 점검 — ETF·SPAC·리츠 혼입 여부 (2026-12-07, 조회 전용).

왜 필요한가
- 업종 중앙값(B안)을 쓰려면 모집단이 '사업회사'여야 한다. ETF·SPAC·리츠가 섞이면
  PER/PBR 중앙값이 왜곡된다.
- corpCode.xml 의 stock_code 가 있는 항목을 '상장'으로 셌는데, 그 안에 무엇이 섞여 있는지
  추정하지 말고 회사명 패턴으로 실제로 세어 본다.

판별 방법과 한계
- corpCode.xml 은 업종·증권구분을 주지 않는다. 그래서 회사명 패턴으로만 분류한다.
      ETF  : 운용사 브랜드 접두어(KODEX/TIGER/KBSTAR/ARIRANG/HANARO/SOL/ACE/PLUS/RISE 등)
      SPAC : 이름에 '기업인수목적'
      리츠 : 이름이 '리츠'로 끝남
- 이름 기반이라 100% 정확하지 않다. 그래서 결과를 '추정'으로 표기하고,
  정확한 구분이 필요하면 KRX 증권구분 자료를 받아야 한다는 점을 함께 남긴다.

안전 원칙
- 조회만 한다. 쓰기·발송·DB 작업이 없다. 키 값은 출력하지 않는다.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
KEY_NAME = 'DART_API_KEY'

for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    if not os.getenv(KEY_NAME) and values.get(KEY_NAME):
        os.environ[KEY_NAME] = values[KEY_NAME]

# 국내 ETF 브랜드 접두어. 운용사별 상품명이 이 이름으로 시작한다.
ETF_BRANDS = ('KODEX', 'TIGER', 'KBSTAR', 'ARIRANG', 'HANARO', 'KINDEX', 'SOL ', 'SOL',
              'ACE', 'PLUS', 'RISE', 'WOORI', '마이다스', '파워', 'TREX', 'FOCUS',
              '마이티', 'BNK', '히어로즈', 'UNICORN', 'TIMEFOLIO', 'VITA', 'KIWOOM')


def main() -> None:
    key = os.getenv(KEY_NAME, '')
    print(json.dumps(dict(key_present=bool(key),
                          run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')),
                     ensure_ascii=False))
    if not key:
        return

    url = 'https://opendart.fss.or.kr/api/corpCode.xml?' + urllib.parse.urlencode({'crtfc_key': key})
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            payload = response.read()
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__), ensure_ascii=False))
        return
    if not payload.startswith(b'PK'):
        print(json.dumps(dict(error='ZIP 아님'), ensure_ascii=False))
        return

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        root = ElementTree.fromstring(archive.read(archive.namelist()[0]))

    listed, etf, spac, reit, samples = 0, 0, 0, 0, []
    for item in root.iter('list'):
        if not (item.findtext('stock_code') or '').strip():
            continue
        listed += 1
        name = (item.findtext('corp_name') or '').strip()
        upper = name.upper()
        if any(upper.startswith(brand.upper()) for brand in ETF_BRANDS):
            etf += 1
            if len(samples) < 10:
                samples.append(name)
        elif '기업인수목적' in name:
            spac += 1
        elif name.endswith('리츠'):
            reit += 1

    print(json.dumps(dict(
        listed_total=listed,
        etf_estimated=etf, spac_estimated=spac, reit_estimated=reit,
        operating_company_estimated=listed - etf - spac - reit,
        etf_samples=samples,
        caveat='회사명 패턴 기반 추정값. 정확한 구분은 KRX 증권구분 자료가 필요함.',
    ), ensure_ascii=False))


if __name__ == '__main__':
    main()
