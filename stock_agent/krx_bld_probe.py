"""KRX 정보데이터시스템 JSON 엔드포인트 탐색 (2026-12-07, 조회 전용).

왜 필요한가
- 가치 지표의 비교 모집단을 공개 자료로 두려면 KOSPI200 구성종목 또는 전종목 PER/PBR 이 필요하다.
- KIS 'ETF 구성종목시세'는 상위 30종목만 준다(확인함). Hero 렌더링 프로브는 150초에도 미완료.
- KRX 화면이 쓰는 JSON 엔드포인트는 렌더링 없이 바로 응답하므로 훨씬 가볍다.
      POST http://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd  (bld 파라미터로 화면 지정)

무엇을 확인하나
- 아래 BLD_CANDIDATES 는 '확정된 값이 아니라 시도값'이다. 어느 것이 실제로 응답하는지 확인만 한다.
- 각 시도마다 HTTP 상태, 응답 최상위 키, 행 수, 필드명, 표본 1건을 그대로 출력한다.
- 응답하지 않으면 그대로 실패로 기록한다. 되는 것처럼 꾸미지 않는다.

안전 원칙
- 공개 통계 화면이 쓰는 조회 엔드포인트만 호출한다. 로그인·우회·CAPTCHA 처리를 하지 않는다.
- 조회만 한다. 쓰기·발송·DB 작업이 없다.
- 호출 간격을 두어 서버에 부담을 주지 않는다.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
URL = 'http://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd'
REFERER = 'http://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd'

# 전 거래일(2026-12-04)을 기준일로 쓴다. 당일은 장 마감 전 자료가 없을 수 있다.
TRD_DD = '20261204'

# 시도할 bld 와 파라미터. 전부 '미확인 후보'이며 실제 응답으로만 판정한다.
BLD_CANDIDATES = [
    ('지수구성종목(후보1)', 'dbms/MDC/STAT/standard/MDCSTAT00601',
     dict(locale='ko_KR', tboxindIdx_finder_equidx0_0='코스피 200', indIdx='1', indIdx2='028',
          codeNmindIdx_finder_equidx0_0='코스피 200', param1indIdx_finder_equidx0_0='',
          trdDd=TRD_DD, money='1', csvxls_isNo='false')),
    ('전종목 PER/PBR/배당수익률(후보1)', 'dbms/MDC/STAT/standard/MDCSTAT03501',
     dict(locale='ko_KR', searchType='1', mktId='STK', trdDd=TRD_DD,
          csvxls_isNo='false')),
    ('전종목 기본정보(후보1)', 'dbms/MDC/STAT/standard/MDCSTAT01901',
     dict(locale='ko_KR', mktId='STK', share='1', csvxls_isNo='false')),
]


def post(bld: str, params: dict) -> dict:
    """getJsonData.cmd 에 POST 한다. 실패해도 예외를 밖으로 던지지 않는다."""
    body = urllib.parse.urlencode(dict(params, bld=bld)).encode()
    request = urllib.request.Request(URL, data=body, method='POST', headers={
        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Accept': 'application/json, text/javascript, */*; q=0.01',
        'Referer': REFERER,
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
                      '(KHTML, like Gecko) Chrome/120.0 Safari/537.36',
    })
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return dict(ok=True, status=response.status, data=json.load(response))
    except Exception as exc:
        return dict(ok=False, error=f'{type(exc).__name__}: {str(exc)[:120]}')


def main() -> None:
    print(json.dumps(dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          url=URL, trdDd=TRD_DD,
                          note='bld 는 모두 미확인 후보이며 응답으로만 판정한다'),
                     ensure_ascii=False))

    for label, bld, params in BLD_CANDIDATES:
        time.sleep(1.0)
        result = post(bld, params)
        if not result['ok']:
            print(json.dumps(dict(label=label, bld=bld, ok=False, error=result['error']),
                             ensure_ascii=False))
            continue
        data = result['data']
        # 응답의 행 목록은 화면마다 키 이름이 다르다(OutBlock_1, output 등). 리스트인 키를 찾는다.
        list_keys = [k for k, v in data.items() if isinstance(v, list)]
        summary = dict(label=label, bld=bld, ok=True, status=result['status'],
                       top_keys=sorted(data.keys()), list_keys=list_keys)
        for key in list_keys:
            rows = data[key]
            summary[f'{key}_count'] = len(rows)
            if rows:
                summary[f'{key}_fields'] = sorted(rows[0].keys())
                summary[f'{key}_sample'] = rows[0]
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
