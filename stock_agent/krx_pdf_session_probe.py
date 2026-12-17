# =============================================================================
# File Name   : stock_agent/krx_pdf_session_probe.py
# Purpose     : KRX 정보데이터시스템 [13108] PDF(Portfolio Deposit File) 화면이 쓰는 JSON 조회를
#               브라우저와 같은 절차(화면 GET 으로 세션 쿠키 → 같은 세션으로 POST)로 1회 시도하는 조회 전용 프로브.
# Author      : Claude
# Created     : 2026-12-13
# 배경        : 2026-12-13 crawler_probe 로 getJsonData.cmd 를 바로 GET 하면 403, 화면 렌더링은 150초 초과.
#               pykrx 가 쓰는 방식(세션 쿠키 + Referer + POST)이 통하는지 확인한다.
# 안전 원칙   : GET 1회 + POST 1회만 한다. 로그인·CAPTCHA·차단 우회를 하지 않는다.
#               응답이 LOGOUT·로그인 요구·HTML 이면 '불가'로 보고하고 끝낸다. 쓰기·발송·DB 없음.
# =============================================================================
from __future__ import annotations

import http.cookiejar
import json
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')
SCREEN = 'https://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd?menuId=MDC0201'   # 세션 쿠키용 화면
JSON_URL = 'https://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd'
REFERER = 'https://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd?menuId=MDC0201'
UA = 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36'
FORM = dict(bld='dbms/MDC/STAT/standard/MDCSTAT05001', locale='ko_KR',
            tboxisuCd_finder_secuprodisu1_0='069500/KODEX 200', isuCd='KR7069500007', isuCd2='069500',
            codeNmisuCd_finder_secuprodisu1_0='KODEX 200', param1isuCd_finder_secuprodisu1_0='',
            trdDd='20261211', share='1', money='1', csvxls_isNo='false')


def main() -> dict:
    """화면 GET(쿠키) → POST 조회 → 결과 요약(상태, 행 수, 필드명, 앞 3행)을 출력한다."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    result = dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'))
    try:
        with opener.open(urllib.request.Request(SCREEN, headers={'User-Agent': UA}), timeout=30) as r:
            result['screen_status'] = r.status
        result['cookies'] = sorted(c.name for c in jar)          # 쿠키 이름만(값은 출력하지 않음)
    except Exception as exc:
        result['screen_error'] = f'{type(exc).__name__}: {getattr(exc, "code", "")}'
    data = urllib.parse.urlencode(FORM).encode()
    headers = {'User-Agent': UA, 'Referer': REFERER, 'X-Requested-With': 'XMLHttpRequest',
               'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
               'Accept': 'application/json, text/javascript, */*; q=0.01'}
    try:
        with opener.open(urllib.request.Request(JSON_URL, data=data, headers=headers, method='POST'),
                         timeout=30) as r:
            body = r.read().decode('utf-8', 'replace')
            result['post_status'] = r.status
    except Exception as exc:
        result['post_error'] = f'{type(exc).__name__}: {getattr(exc, "code", "")}'
        print(json.dumps(result, ensure_ascii=False))
        return result
    try:
        payload = json.loads(body)
    except ValueError:                                          # LOGOUT·HTML 등 JSON 이 아니면 그대로 짧게 보고
        result['verdict'] = '불가(JSON 아님)'
        result['body_head'] = body[:200]
        print(json.dumps(result, ensure_ascii=False))
        return result
    rows = next((v for v in payload.values() if isinstance(v, list)), [])
    result.update(verdict='성공' if len(rows) >= 150 else '불충분', top_keys=sorted(payload.keys()),
                  rows=len(rows), fields=sorted(rows[0].keys()) if rows else [], sample=rows[:3])
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
