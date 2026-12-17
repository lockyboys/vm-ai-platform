# =============================================================================
# File Name   : stock_agent/kis_kospi200_continuation_probe.py
# Purpose     : KIS ETF 구성종목시세(FHKST121600C0)로 KODEX 200(069500) 전체 구성종목(약 200)을
#               연속조회(tr_cont 헤더)로 받을 수 있는지 확인하는 조회 전용 탐색 스크립트.
# Author      : Claude
# Created     : 2026-12-13
# 배경        : 2026-12-07 kis_kospi200_probe.py 로 1회 조회 시 30종목만 왔다. 그래서 가치 비교 기준이
#               'KODEX200 상위 30종목 중앙값'에 머물러 있다. KIS 는 응답 헤더 tr_cont 가 'F'/'M' 이면
#               다음 페이지가 있다는 뜻이고, 요청 헤더 tr_cont='N' 으로 다음 페이지를 받는다(KIS 공통 규칙).
#               이 API 에도 적용되는지 추측하지 않고 실제 응답으로 확인한다.
# 안전 원칙   : 조회만 한다(쓰기·발송·DB 없음, 주문 경로는 화이트리스트에 없음). 키 값은 출력하지 않는다.
#               최대 10페이지에서 멈춘다.
# =============================================================================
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
KEY_NAMES = (config.STOCK_ANALYSIS['kis_app_key_env'], config.STOCK_ANALYSIS['kis_app_secret_env'])

# .env → secrets 파일 순서로 KIS 키를 환경변수에 올린다(값은 출력하지 않음). kis_kospi200_probe.py 와 같은 방식.
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    for name in KEY_NAMES:
        if not os.getenv(name) and values.get(name):
            os.environ[name] = values[name]

from harness.stock_analysis import KisMarketData, SETTINGS  # noqa: E402

ETF = '069500'      # KODEX 200
MAX_PAGES = 10      # 무한 반복 방지


def fetch_page(client: KisMarketData, tr_cont: str) -> tuple[dict, str]:
    """구성종목시세 1페이지를 받아 (본문, 응답 헤더 tr_cont) 를 돌려준다. tr_cont='' 는 첫 조회, 'N' 은 다음 페이지."""
    route, tr_id = SETTINGS['kis_routes']['ETF_COMPONENTS']
    params = dict(FID_COND_MRKT_DIV_CODE='J', FID_COND_SCR_DIV_CODE='11216', FID_INPUT_ISCD=ETF)
    url = SETTINGS['kis_base_url'] + route + '?' + urllib.parse.urlencode(params)
    headers = dict(authorization='Bearer ' + client.token, appkey=client.app_key,
                   appsecret=client.app_secret, tr_id=tr_id, custtype='P', tr_cont=tr_cont)
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers, method='GET'),
                                timeout=30) as response:
        return json.load(response), (response.headers.get('tr_cont') or '').strip()


def main() -> dict:
    """첫 페이지 → 응답 tr_cont 가 F/M 이면 'N' 으로 이어 받기 → 고유 종목 수를 출력한다."""
    client = KisMarketData()
    if not client.token:
        client._token()
    codes, pages, tr_cont = [], [], ''
    output1_keys = []
    for page_no in range(1, MAX_PAGES + 1):
        try:
            data, next_flag = fetch_page(client, tr_cont)
        except Exception as exc:                                  # 오류 이름만 남긴다(URL·키 노출 방지)
            pages.append(dict(page=page_no, error=type(exc).__name__))
            break
        rows = data.get('output2') or []
        if page_no == 1 and isinstance(data.get('output1'), dict):
            output1_keys = sorted(data['output1'].keys())       # 구성종목 수 필드가 있는지 확인용
        page_codes = [(r.get('stck_shrn_iscd') or '').strip() for r in rows]
        codes.extend(c for c in page_codes if c)
        pages.append(dict(page=page_no, rt_cd=data.get('rt_cd'), msg_cd=data.get('msg_cd'),
                          rows=len(rows), response_tr_cont=next_flag,
                          first=page_codes[0] if page_codes else None,
                          last=page_codes[-1] if page_codes else None))
        if next_flag not in ('F', 'M') or not rows:              # 다음 페이지 없음
            break
        tr_cont = 'N'
        time.sleep(0.5)                                          # 호출 간격(초당 제한 여유)
    output1 = {}
    try:
        first, _ = fetch_page(client, '')                        # output1 의 구성종목 수 관련 값만 따로 본다
        o1 = first.get('output1') or {}
        output1 = {k: o1[k] for k in o1 if 'cnt' in k or 'cnfg' in k or 'issu' in k}
    except Exception as exc:
        output1 = dict(error=type(exc).__name__)
    result = dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'), etf=ETF,
                  pages=pages, total_rows=len(codes), unique_codes=len(set(codes)),
                  output1_keys=output1_keys, output1_count_fields=output1)
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
