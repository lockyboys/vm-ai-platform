"""KODEX 200(069500) 구성종목 조회 응답 구조 확인 (2026-12-07, 조회 전용 탐색).

왜 필요한가
- 가치 지표의 비교 모집단을 '후보 20종목'(근거 없음)에서 KOSPI200(공개 지수)으로 바꾸기로 했다.
- KIS 'ETF 구성종목시세'(/uapi/etfetn/v1/quotations/inquire-component-stock-price,
  TR FHKST121600C0)로 069500 을 조회하면 KOSPI200 구성종목을 받을 수 있다.
- 다만 응답 필드명과 PER/PBR 포함 여부를 모른다. 추측하지 않고 실제 응답을 덤프해 확인한다.

확인할 것
  ① 구성종목 개수가 200 내외인가
  ② 종목코드·종목명 필드명이 무엇인가
  ③ PER/PBR 이 함께 오는가 (오면 200회 개별 조회를 생략할 수 있다)

안전 원칙
- 조회만 한다. 쓰기·발송·DB 작업이 없다. 주문 경로는 화이트리스트에 아예 없다.
- 키는 메모리에만 두고 값을 출력하지 않는다.
- 응답 전체를 찍으면 길어서 필드명과 앞부분 표본만 보여 준다.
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
KEY_NAMES = (config.STOCK_ANALYSIS['kis_app_key_env'],
             config.STOCK_ANALYSIS['kis_app_secret_env'])

for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    for name in KEY_NAMES:
        if not os.getenv(name) and values.get(name):
            os.environ[name] = values[name]

from harness.stock_analysis import KisMarketData, SETTINGS  # noqa: E402

ETF = '069500'   # KODEX 200 — KOSPI200 추종 ETF


def main() -> None:
    client = KisMarketData()
    route, tr_id = SETTINGS['kis_routes']['ETF_COMPONENTS']
    print(json.dumps(dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          etf=ETF, route=route, tr_id=tr_id), ensure_ascii=False))

    if not client.token:
        client._token()
    # 공식 문서상 ETF 구성종목시세는 시장구분(J)과 종목코드를 받는다. 다른 파라미터는 넣지 않는다.
    # 1차 시도에서 "ERROR INPUT FIELD NOT FOUND [FID_COND_SCR_DIV_CODE]" 가 났다.
    # KIS 는 화면번호(FID_COND_SCR_DIV_CODE)를 함께 요구하며, 이 API 의 화면번호는
    # TR ID(FHKST121600C0) 안의 11216 이다.
    params = dict(FID_COND_MRKT_DIV_CODE='J', FID_COND_SCR_DIV_CODE='11216',
                  FID_INPUT_ISCD=ETF)
    url = SETTINGS['kis_base_url'] + route + '?' + urllib.parse.urlencode(params)
    headers = dict(authorization='Bearer ' + client.token, appkey=client.app_key,
                   appsecret=client.app_secret, tr_id=tr_id, custtype='P')
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method='GET'),
                                    timeout=30) as response:
            data = json.load(response)
    except Exception as exc:
        print(json.dumps(dict(error=type(exc).__name__), ensure_ascii=False))
        return

    print(json.dumps(dict(rt_cd=data.get('rt_cd'), msg_cd=data.get('msg_cd'),
                          msg1=data.get('msg1'), top_keys=sorted(data.keys())),
                     ensure_ascii=False))

    # output1/output2 중 리스트로 오는 쪽이 구성종목이다. 어느 쪽인지 모르므로 둘 다 살핀다.
    for name in ('output', 'output1', 'output2'):
        block = data.get(name)
        if isinstance(block, list):
            print(json.dumps(dict(block=name, count=len(block),
                                  fields=sorted(block[0].keys()) if block else []),
                             ensure_ascii=False))
            for row in block[:3]:
                print(json.dumps(dict(block=name, sample=row), ensure_ascii=False))
        elif isinstance(block, dict):
            print(json.dumps(dict(block=name, type='dict', fields=sorted(block.keys())),
                             ensure_ascii=False))


if __name__ == '__main__':
    main()
