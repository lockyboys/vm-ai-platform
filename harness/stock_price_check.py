# -*- coding: utf-8 -*-
"""
보유 종목 시세 조회 스크립트
- 국내 종목: pykrx (KRX 일별 OHLCV)
- 해외 종목: yfinance (Yahoo Finance)
작성: 2026-12-06
"""
import warnings
import datetime as dt

warnings.filterwarnings("ignore")

from pykrx import stock          # 국내 시세
import yfinance as yf            # 해외 시세

# 국내 보유 종목 (종목코드: 표시명)
KR_STOCKS = {
    "028670": "팬오션",
    "139130": "iM금융지주",
}

# 해외 보유 종목 (티커: 표시명)
US_STOCKS = {
    "SPY": "SPY (S&P500 ETF)",
    "KO": "코카콜라",
    "SCHD": "SCHD (배당 ETF)",
    "KIM": "킴코리얼리티",
    "PG": "프록터앤드갬블",
    "JNJ": "존슨앤드존슨",
}


def fetch_kr():
    """pykrx로 국내 종목 최근 종가/전일대비 조회"""
    today = dt.date.today()
    start = (today - dt.timedelta(days=20)).strftime("%Y%m%d")  # 휴장일 감안 20일
    end = today.strftime("%Y%m%d")
    print("=== 국내 (pykrx, KRW) ===")
    for code, name in KR_STOCKS.items():
        try:
            df = stock.get_market_ohlcv(start, end, code)
            df = df[df["거래량"] > 0]            # 휴장/거래없는 날 제거
            last = df.iloc[-1]
            prev = df.iloc[-2]
            chg = (last["종가"] - prev["종가"]) / prev["종가"] * 100
            print(f"{name}|{code}|{int(last['종가'])}|{chg:+.2f}%|{df.index[-1].date()}")
        except Exception as e:
            print(f"{name}|{code}|조회실패|{type(e).__name__}: {e}")


def fetch_us():
    """yfinance로 해외 종목 최근 종가/전일대비 조회"""
    print("=== 해외 (yfinance, USD) ===")
    for tk, name in US_STOCKS.items():
        try:
            hist = yf.Ticker(tk).history(period="1mo", auto_adjust=False)
            hist = hist[hist["Volume"] > 0]
            last = hist["Close"].iloc[-1]
            prev = hist["Close"].iloc[-2]
            chg = (last - prev) / prev * 100
            print(f"{name}|{tk}|{last:.2f}|{chg:+.2f}%|{hist.index[-1].date()}")
        except Exception as e:
            print(f"{name}|{tk}|조회실패|{type(e).__name__}: {e}")


if __name__ == "__main__":
    fetch_kr()
    print()
    fetch_us()
