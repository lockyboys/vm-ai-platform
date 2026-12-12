"""pick-small-budget-stocks 스킬용 KIS 일봉 지표 스캔 (조회 전용).

목적
- 스킬 2장 스코어카드 채점에 필요한 차트 지표(20/50일선, 기울기, 25일 이격도,
  ATR(N), 20일 신고가/10일 신저가, 3/6/12개월 상대강도, 20일 평균 거래대금)를
  한국투자 Open API 일봉으로 계산해 JSON 한 줄씩 출력한다.

안전 원칙
- 기존 harness/stock_analysis.py 의 KisMarketData 를 재사용한다.
  그 클래스는 config.STOCK_ANALYSIS['kis_routes'] 에 등록된 시세 GET 경로/TR ID 만
  허용하므로 주문·계좌 API 는 호출할 수 없다.
- 비밀값(KIS_APP_KEY/KIS_APP_SECRET)은 메모리에만 두고, 존재 여부(True/False)만 출력한다.
- DB 쓰기·파일 쓰기·git 작업을 하지 않는다.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

# 프로젝트 루트(/data/vm_project)를 import 경로에 넣어 공통 config/common 모듈을 재사용한다.
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values  # noqa: E402
import config  # noqa: E402

# run_stock_analysis.py 와 같은 방식으로 .env → 보호 secrets 파일 순서로 두 값만 로드한다.
# 이미 환경변수에 있으면 덮어쓰지 않는다. 읽기 실패(권한 등)는 조용히 빈 값으로 처리한다.
KEY_NAMES = (config.STOCK_ANALYSIS['kis_app_key_env'], config.STOCK_ANALYSIS['kis_app_secret_env'])
for filename in (ROOT / '.env', Path(config.SPS_MCP_WORKER_SECRETS_FILE)):
    try:
        values = dotenv_values(filename) if filename.is_file() else {}
    except (OSError, PermissionError):
        values = {}
    for name in KEY_NAMES:
        if not os.getenv(name) and values.get(name):
            os.environ[name] = values[name]

from harness.stock_analysis import KisMarketData, parse_bars, SETTINGS  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
TARGET_BARS = 260  # 12개월 상대강도(252거래일) + 여유

# 벤치마크: 지수 API 는 허용 경로가 아니므로 지수 추종 ETF 로 대신한다.
BENCH = {'KR': ('069500', None), 'US': ('SPY', 'AMS')}

# 후보군: 시가총액·거래대금이 큰 대형주(하드 제외의 동전주·저유동성 조건을 먼저 피하기 위함).
CANDIDATES = [
    ('KR', '005930', None), ('KR', '000660', None), ('KR', '373220', None),
    ('KR', '207940', None), ('KR', '005380', None), ('KR', '000270', None),
    ('KR', '105560', None), ('KR', '055550', None), ('KR', '012450', None),
    ('KR', '329180', None), ('KR', '034020', None), ('KR', '035420', None),
    ('KR', '068270', None), ('KR', '042660', None), ('KR', '267260', None),
    ('KR', '010120', None), ('KR', '086790', None), ('KR', '015760', None),
    ('US', 'AAPL', 'NAS'), ('US', 'MSFT', 'NAS'), ('US', 'NVDA', 'NAS'),
    ('US', 'AMZN', 'NAS'), ('US', 'GOOGL', 'NAS'), ('US', 'META', 'NAS'),
    ('US', 'AVGO', 'NAS'), ('US', 'COST', 'NAS'), ('US', 'TSLA', 'NAS'),
    ('US', 'AMD', 'NAS'), ('US', 'JPM', 'NYS'), ('US', 'XOM', 'NYS'),
    ('US', 'LLY', 'NYS'), ('US', 'WMT', 'NYS'), ('US', 'UNH', 'NYS'),
]


def kis_get(client: KisMarketData, route: str, params: dict, tr_id: str) -> dict:
    """기존 KisMarketData._request 와 같은 조회 전용 호출이지만, 실패 시 KIS 오류 코드를 보여 준다.

    - 허용 경로/TR ID 대조, 토큰 재사용, 호출 간격·timeout 은 기존 클래스 것을 그대로 쓴다.
    - msg_cd/msg1 은 KIS 가 돌려주는 안내 문구라 키 값이 들어 있지 않다.
    """
    if (route, tr_id) not in SETTINGS['kis_routes'].values():
        raise ValueError('조회 전용 시세 경로만 허용합니다')
    if not client.token:
        client._token()
    url = SETTINGS['kis_base_url'] + route + '?' + urllib.parse.urlencode(params)
    headers = dict(authorization='Bearer ' + client.token, appkey=client.app_key,
                   appsecret=client.app_secret, tr_id=tr_id, custtype='P')
    data = client._io(urllib.request.Request(url, headers=headers, method='GET'))
    if data.get('rt_cd') != '0':
        raise RuntimeError(f"KIS 오류 {data.get('msg_cd')}: {data.get('msg1')}")
    return data


def fetch_bars(client: KisMarketData, symbol: str, market: str, exchange: str | None) -> list[dict]:
    """완료 일봉을 과거 방향으로 페이지를 넘기며 TARGET_BARS 개까지 모은다.

    - 당일 장중 봉을 피하려고 종료일을 '어제(KST)'로 고정한다.
    - 한 페이지 응답이 비거나 날짜가 더 이상 과거로 가지 않으면 멈춘다(무한 루프 방지).
    """
    route, tr_id = SETTINGS['kis_routes'][market]
    end = datetime.now(KST).date() - timedelta(days=1)
    rows: list[dict] = []
    for _ in range(6):
        if market == 'KR':
            params = dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=symbol,
                          FID_INPUT_DATE_1=(end - timedelta(days=180)).strftime('%Y%m%d'),
                          FID_INPUT_DATE_2=end.strftime('%Y%m%d'),
                          FID_PERIOD_DIV_CODE='D', FID_ORG_ADJ_PRC='0')
        else:
            params = dict(AUTH='', EXCD=exchange, SYMB=symbol, GUBN='0',
                          BYMD=end.strftime('%Y%m%d'), MODP='1')
        page = [r for r in kis_get(client, route, params, tr_id).get('output2', [])
                if r and (r.get('stck_bsop_date') or r.get('xymd'))]
        if not page:
            break
        rows.extend(page)
        parsed = parse_bars(rows, market)
        if len(parsed) >= TARGET_BARS:
            return parsed[-TARGET_BARS:]
        new_end = date.fromisoformat(parsed[0]['date']) - timedelta(days=1)
        if new_end >= end:
            break
        end = new_end
    return parse_bars(rows, market)


def sma(values: list[float], n: int, offset: int = 0) -> float | None:
    """끝에서 offset 만큼 앞에서 끝나는 n일 단순이동평균. 데이터 부족 시 None(미확인)."""
    end = len(values) - offset
    if end < n:
        return None
    window = values[end - n:end]
    return sum(window) / n


def ret(closes: list[float], n: int) -> float | None:
    """n거래일 수익률(%). 데이터 부족 시 None."""
    if len(closes) <= n:
        return None
    return (closes[-1] / closes[-1 - n] - 1) * 100


def metrics(bars: list[dict], bench: list[dict]) -> dict:
    """스코어카드 채점용 지표를 계산한다. 계산 불가 값은 None 으로 남긴다."""
    closes = [b['close'] for b in bars]
    highs = [b['high'] for b in bars]
    lows = [b['low'] for b in bars]
    vols = [b['volume'] for b in bars]
    bclose = {b['date']: b['close'] for b in bench}

    # ATR(20): 고가-저가, |고가-전일종가|, |저가-전일종가| 중 최대값의 20일 평균.
    trs = [max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
           for i in range(1, len(bars))]
    atr = sum(trs[-20:]) / 20 if len(trs) >= 20 else None

    s20, s50, s25 = sma(closes, 20), sma(closes, 50), sma(closes, 25)
    s20_prev, s50_prev = sma(closes, 20, 5), sma(closes, 50, 10)

    # 상대강도: 같은 기간 벤치마크 ETF 수익률과의 차이(%p). 벤치마크와 날짜를 맞춰 계산한다.
    rel = {}
    for label, n in (('3m', 63), ('6m', 126), ('12m', 252)):
        r = ret(closes, n)
        d0, d1 = (bars[-1 - n]['date'], bars[-1]['date']) if len(bars) > n else (None, None)
        if r is None or d0 not in bclose or d1 not in bclose:
            rel[label] = None
        else:
            rel[label] = round(r - (bclose[d1] / bclose[d0] - 1) * 100, 2)

    prior20_high = max(highs[-21:-1]) if len(highs) >= 21 else None
    prior10_low = min(lows[-11:-1]) if len(lows) >= 11 else None
    turnover20 = sum(c * v for c, v in zip(closes[-20:], vols[-20:])) / 20 if len(closes) >= 20 else None
    vol20 = sum(vols[-21:-1]) / 20 if len(vols) >= 21 else None

    def r2(x):
        return None if x is None else round(x, 4)

    return dict(
        last_date=bars[-1]['date'], bars=len(bars), close=closes[-1],
        sma20=r2(s20), sma50=r2(s50),
        sma20_rising=None if s20 is None or s20_prev is None else s20 > s20_prev,
        sma50_rising=None if s50 is None or s50_prev is None else s50 > s50_prev,
        above_sma20=None if s20 is None else closes[-1] > s20,
        above_sma50=None if s50 is None else closes[-1] > s50,
        disparity25=None if s25 is None else round(closes[-1] / s25 * 100, 2),
        atr20=r2(atr), stop_2n_pct=None if atr is None else round(2 * atr / closes[-1] * 100, 2),
        prior20_high=prior20_high, new_20d_high=None if prior20_high is None else closes[-1] > prior20_high,
        prior10_low=prior10_low,
        rel_strength_pp=rel,
        avg_turnover20=r2(turnover20),
        last_volume_ratio=None if not vol20 else round(vols[-1] / vol20, 2),
    )


def main() -> None:
    # 1) 키 존재 여부만 출력한다(값은 절대 출력하지 않음).
    present = {name: bool(os.getenv(name)) for name in KEY_NAMES}
    print(json.dumps({'kis_keys_present': present, 'base_url': SETTINGS['kis_base_url'],
                      'run_at_kst': datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False))
    if not all(present.values()):
        print(json.dumps({'status': '중단', 'reason': 'KIS 키 값 미확인'}, ensure_ascii=False))
        return

    client = KisMarketData()
    # 2) 벤치마크 먼저 조회. 실패하면 상대강도를 계산할 수 없으므로 중단한다.
    bench = {}
    for market, (sym, exch) in BENCH.items():
        try:
            bench[market] = fetch_bars(client, sym, market, exch)
            print(json.dumps({'benchmark': sym, 'market': market, 'bars': len(bench[market]),
                              'last_date': bench[market][-1]['date']}, ensure_ascii=False))
        except Exception as exc:  # 원인 메시지만 출력(키·요청본문은 KisMarketData 가 숨김)
            print(json.dumps({'benchmark': sym, 'error': str(exc)}, ensure_ascii=False))
            return

    # 3) 후보별 지표 계산. 한 종목 실패가 전체를 멈추지 않도록 종목 단위로 예외를 잡는다.
    for market, sym, exch in CANDIDATES:
        try:
            bars = fetch_bars(client, sym, market, exch)
            print(json.dumps({'symbol': sym, 'market': market, **metrics(bars, bench[market])},
                             ensure_ascii=False))
        except Exception as exc:
            print(json.dumps({'symbol': sym, 'market': market, 'error': str(exc)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
