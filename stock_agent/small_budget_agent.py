# =============================================================================
# File Name   : stock_agent/small_budget_agent.py
# Purpose     : B(소액 선별, pick-small-budget-stocks 스킬 8개 항목·75점·총 50만원)를 매일 같은 기준으로 계산하는 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : KRX 유가증권 일별매매정보(전 영업일 전 종목)로 후보를 고르고, KIS 일봉·현재가 상태와 DART 실적·주요사항보고로
#               하드 제외와 8개 항목을 채점해 최대 3종목과 차수별 수량을 낸다. 조회만 하며 주문·발송·DB 쓰기는 없다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 지시: "B 는 ① 예약 작업에서 보완 → ② 오케스트레이터에 구현을 마치면 ②로 교체")
# =============================================================================
"""소액 종목 선별(B) 에이전트.

기준 (anthropic-skills:pick-small-budget-stocks, 2026-12-11 예약 작업 프롬프트와 같은 값)
- 총 투자금 50만원, 최대 3종목, 통과 75점, 종목당 상한 min(35%, 100%÷3) × 50만원 = 166,666원.
- 종목당 최대 손실 = 투자금의 2%(1만원). 무효화가 = 진입가 − 2×ATR(20일). 수량 = 1만원 ÷ (2×ATR), 상한 이내.
  첫 진입은 75~84점이면 목표 수량의 1/4, 85점 이상이면 1/2(최소 1주). 추가 매수는 수익 중일 때만(물타기 금지).
- 국내 주가 5천~1만6천원대를 우선 후보로 넣는다(사용자 선호). 낮은 주가 자체는 점수 근거가 아니다.

후보 고르기 (screen_krx)
- KRX 유가증권 일별매매정보(KRX_AUTH_KEY, krx_openapi_probe.call 재사용)의 기준일 전 종목 중
  종가 5,000~16,000원, 시가총액 1,000억원 이상, 당일 거래대금 10억원 이상, 보통주(종목코드 끝자리 0)를
  거래대금 순으로 MAX_CANDIDATES 개. 코스닥·미국은 아직 대상이 아니다(코스닥 KRX 서비스 미신청, 미국은 미구현).

하드 제외 (확인 못 한 값은 통과시키지 않는다 — 스킬 2-2)
- 관리종목·투자경고/위험·거래정지: KIS 현재가 응답 mang_issu_cls_code·mrkt_warn_cls_code·temp_stop_yn(필드가 없으면 '미확인' 제외)
- 시가총액 1,000억원 미만, 20일 평균 거래대금 10억원 미만(KIS 일봉 종가×거래량 근사)
- 최근 1년 유상증자·CB·BW 발행 결정 2건 이상(DART list.json 주요사항보고 제목 검색, 조회 실패는 '미확인' 제외)
- 하루 30% 이상 급등 직후, 종가가 하락하는 50일선 아래, 손익비 2:1 미만, 1만원 손실 한도·종목당 상한으로 1주도 못 사는 경우

8개 항목 채점 (합계 100, 확인 못 한 항목은 0점)
  추세·상대강도 20 : [63일 상대강도>0, 종가>20일선, 20일선 상승, 종가>50일선, 50일선 상승] 충족 수 × 4
                     (스킬의 6·12개월 상대강도는 일봉 70개라 계산 못 함 → 미확인)
  진입 품질 15     : 20일 종가 신고가 돌파 또는 20일선 눌림목 반등(±2%), 거래량이 20일 평균 이상이면 15·아니면 10,
                     25일 이격도 115 이상이면 최대 5
  손익비 15        : 목표 = 종가 + 최근 20일 박스 높이(고가 최고 − 저가 최저, 실무의 '측정 이동' 규칙 — 학술 근거 없음),
                     손실 = 2×ATR. 3 이상 15, 2.5 이상 11, 2 이상 7, 2 미만 하드 제외
  이익 개선 15     : DART 3분기 누계 영업이익 증가율 구간 0/5/10/15/25% (score_korea20_agent.points 재사용)
  재무 10          : 영업현금흐름/매출 구간 0/5/10/15/25%
  밸류에이션 10    : KODEX200 상위30 PER 중앙값 대비 할인율 구간 −10/0/10/20/30%
  소액 적합성 10   : 종목당 상한으로 1주 이상 살 수 있으면 5 + 20일 평균 거래대금 50억원 대비 비율 × 5
  변동성 5         : 2×ATR ÷ 종가 ≤ 15% 이면 5

LangGraph 구성 (build_app 참고)
    check_keys ─┬─(키 없음)→ report_missing_keys → END
                └─(키 있음)→ screen_krx ─┬─(후보 없음)→ summarize → END
                                         └→ collect_candidates → score_candidates → summarize → END
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import TypedDict
from uuid import uuid4
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# 원본 에이전트를 import 하면 KIS·DART·KRX 키 이름이 환경변수로 올라온다(값은 출력하지 않는다).
from stock_agent import krx_openapi_probe  # noqa: E402
from stock_agent import score_korea20_agent as scorer  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
STATE_DIR = ROOT / 'logs' / 'small_budget_agent'
BUDGET = 500_000                    # 총 투자금(스킬 기본값, 실제 금액 미확인)
MAX_PICKS = 3
PASS_B = 75
CAP_PER_STOCK = int(min(0.35, 1 / MAX_PICKS) * BUDGET)   # 166,666원
RISK_PER_STOCK = int(BUDGET * 0.02)                       # 1만원
PRICE_RANGE = (5_000, 16_000)       # 사용자 선호 가격대(우선 후보)
MIN_MKTCAP = 1e11                   # 1,000억원
MIN_VALUE = 1e9                     # 거래대금 10억원
MAX_CANDIDATES = 25                 # KIS·DART 호출 수 제한(후보당 KIS 약 4회, DART 약 4회)
DILUTION_WORDS = ('유상증자결정', '전환사채권발행결정', '신주인수권부사채권발행결정')


# ---------------------------------------------------------------------------
# 순수 함수 (tests/test_small_budget_agent.py 에서 검사)
# ---------------------------------------------------------------------------
def screen(rows: list[dict] | None, limit: int = MAX_CANDIDATES) -> list[dict]:
    """KRX 일별매매정보 행에서 가격대·시총·거래대금·보통주 조건을 만족하는 후보를 거래대금 순으로 고른다."""
    n = scorer.number
    out = []
    for r in rows or []:
        code, close, cap, value = (r.get('ISU_CD') or '').strip(), n(r.get('TDD_CLSPRC')), n(r.get('MKTCAP')), n(r.get('ACC_TRDVAL'))
        if (len(code) == 6 and code.endswith('0') and close and cap and value
                and PRICE_RANGE[0] <= close <= PRICE_RANGE[1] and cap >= MIN_MKTCAP and value >= MIN_VALUE):
            out.append(dict(code=code, name=(r.get('ISU_NM') or '').strip(), close=close, mktcap=cap, value=value))
    return sorted(out, key=lambda x: x['value'], reverse=True)[:limit]


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def status_flags(output: dict | None) -> list[str]:
    """KIS 현재가 응답의 관리·경고·정지 필드를 검사해 하드 제외 사유 목록을 돌려준다(필드가 없으면 '미확인')."""
    if not output or not all(k in output for k in ('mang_issu_cls_code', 'mrkt_warn_cls_code', 'temp_stop_yn')):
        return ['관리·경고·정지 여부 미확인']
    flags = []
    if (output.get('mang_issu_cls_code') or 'N').upper() == 'Y':
        flags.append('관리종목')
    if (output.get('mrkt_warn_cls_code') or '00') in ('02', '03'):
        flags.append('투자경고·위험')
    if (output.get('temp_stop_yn') or 'N').upper() == 'Y':
        flags.append('거래정지')
    return flags


def dilution_count(rows: list[dict] | None) -> int:
    """DART 주요사항보고 목록에서 유상증자·CB·BW 발행 결정 공시 수를 센다(정정공시 포함)."""
    return sum(any(w in (r.get('report_nm') or '') for w in DILUTION_WORDS) for r in rows or [])


def score_b(cand: dict, bench: list[dict], per_median: float | None) -> dict:
    """후보 1개를 8개 항목으로 채점하고 하드 제외·수량을 계산한다. bars 가 64개 미만이면 하드 제외(미확인)."""
    bars = cand.get('bars') or []
    hard = list(cand.get('flags') or [])
    items = dict(trend=0, entry=0, rr=0, profit=0, finance=0, value=0, fit=0, vol=0)
    if len(bars) < 64 or len(bench) < 64:
        return dict(cand, items=items, total=0, hard=hard + ['일봉 부족(64개 미만) — 미확인'], plan=None, metrics={})
    closes = [b['close'] for b in bars]
    highs, lows, vols = [b['high'] for b in bars], [b['low'] for b in bars], [b['volume'] or 0 for b in bars]
    c = closes[-1]
    ma20, ma20_prev = _mean(closes[-20:]), _mean(closes[-25:-5])
    ma50, ma50_prev = _mean(closes[-50:]), _mean(closes[-60:-10])
    rs = (c / closes[-64] - 1) - (bench[-1]['close'] / bench[-64]['close'] - 1)
    trs = [max(h - lo, abs(h - pc), abs(lo - pc)) for h, lo, pc in zip(highs[-20:], lows[-20:], closes[-21:-1])]
    atr = _mean(trs) or 0
    value20 = _mean([x * v for x, v in zip(closes[-20:], vols[-20:])]) or 0
    # 1) 추세·상대강도 20
    checks = [rs > 0, c > ma20, ma20 > ma20_prev, c > ma50, ma50 > ma50_prev]
    items['trend'] = 4 * sum(checks)
    # 2) 진입 품질 15
    breakout = c >= max(closes[-21:-1])
    pullback = c > ma20 and abs(c / ma20 - 1) <= 0.02 and c > closes[-2] and ma20 > ma20_prev
    vol_ok = vols[-1] >= (_mean(vols[-21:-1]) or 0)
    entry = (15 if vol_ok else 10) if (breakout or pullback) else 0
    disparity = c / _mean(closes[-25:]) * 100
    items['entry'] = min(entry, 5) if disparity >= 115 else entry
    # 3) 손익비 15 — 목표 = 종가 + 20일 박스 높이, 손실 = 2×ATR
    box = max(highs[-20:]) - min(lows[-20:])
    rr = box / (2 * atr) if atr else 0
    items['rr'] = 15 if rr >= 3 else 11 if rr >= 2.5 else 7 if rr >= 2 else 0
    # 4~6) 이익·재무·밸류 (DART·KIS, score_korea20_agent 재사용)
    profit = scorer.growth(cand.get('operating'))
    items['profit'] = scorer.points(profit, (0, 5, 10, 15, 25), 15)
    rev = (cand.get('revenue') or (None, None))[0]
    ocf = (cand['cashflow'] / rev * 100) if cand.get('cashflow') is not None and rev else None
    items['finance'] = scorer.points(ocf, (0, 5, 10, 15, 25), 10)
    per = cand.get('per')
    disc = ((per_median - per) / per_median * 100) if per and per > 0 and per_median else None
    items['value'] = scorer.points(disc, (-10, 0, 10, 20, 30), 10)
    # 7) 소액 적합성·유동성 10, 8) 변동성 5
    affordable = c <= CAP_PER_STOCK
    items['fit'] = (5 if affordable else 0) + int(5 * min(1.0, value20 / 5e9))
    items['vol'] = 5 if atr and 2 * atr / c <= 0.15 else 0
    # 하드 제외
    if cand.get('mktcap') is not None and cand['mktcap'] < MIN_MKTCAP:
        hard.append('시가총액 1,000억원 미만')
    if value20 < MIN_VALUE:
        hard.append('20일 평균 거래대금 10억원 미만')
    if closes[-2] and c / closes[-2] - 1 >= 0.30:
        hard.append('하루 30% 이상 급등 직후')
    if c < ma50 and ma50 < ma50_prev:
        hard.append('하락하는 50일선 아래')
    if rr < 2:
        hard.append(f'손익비 2:1 미만({rr:.2f})')
    if not affordable:
        hard.append('종목당 상한으로 1주도 못 삼')
    target_qty = min(int(RISK_PER_STOCK // (2 * atr)) if atr else 0, int(CAP_PER_STOCK // c))
    if target_qty < 1:
        hard.append('1만원 손실 한도 안에서 1주도 못 삼')
    total = sum(items.values())
    plan = None
    if target_qty >= 1:
        first = max(1, target_qty // (2 if total >= 85 else 4))
        plan = dict(entry=c, stop=round(c - 2 * atr), target=round(c + box), target_qty=target_qty,
                    first_qty=first, first_amount=int(first * c), max_amount=int(target_qty * c))
    metrics = dict(rs_pct=round(rs * 100, 2), ma20=round(ma20), ma50=round(ma50), atr=round(atr, 1),
                   value20=int(value20), rr=round(rr, 2), breakout=breakout, pullback=pullback,
                   disparity25=round(disparity, 1), profit_growth=profit, ocf_margin=ocf, per_discount=disc,
                   date=bars[-1]['date'])
    return dict(cand, items=items, total=total, hard=hard, plan=plan, metrics=metrics)


def select(scored: list[dict]) -> tuple[list[dict], list[dict]]:
    """통과(75점 이상·하드 제외 없음) 최대 3종목과 관찰 후보(나머지 상위 3)를 돌려준다. 동점은 손익비 큰 순."""
    order = sorted(scored, key=lambda x: (x['total'], (x.get('metrics') or {}).get('rr', 0)), reverse=True)
    passed = [s for s in order if s['total'] >= PASS_B and not s['hard']][:MAX_PICKS]
    watch = [s for s in order if s not in passed][:3]
    return passed, watch


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    day: str             # KRX 기준일 YYYYMMDD(전 영업일)
    per_median: float    # 오케스트레이터가 넘기는 KODEX200 상위30 PER 중앙값(없으면 밸류 0점)
    keys_ok: bool
    candidates: list     # screen 결과
    scored: list         # score_b 결과
    result: dict         # 최종 요약


def keys_node(state: AgentState) -> dict:
    """KIS·DART·KRX 키 존재 여부만 확인한다(값은 출력하지 않는다)."""
    names = list(scorer.KEY_NAMES) + [krx_openapi_probe.KEY_NAME]
    return {'keys_ok': all(os.getenv(n) for n in names)}


def route_after_keys(state: AgentState) -> str:
    """분기: 키가 없으면 'missing'."""
    return 'run' if state.get('keys_ok') else 'missing'


def missing_node(state: AgentState) -> dict:
    """키 미설정이면 조회하지 않는다."""
    return {'result': dict(status='키 미설정 — 조회하지 않음', picks=[], watch=[])}


def screen_node(state: AgentState) -> dict:
    """KRX 기준일 전 종목 행에서 후보를 고른다. 행이 없으면(미발표·휴장) 후보 0."""
    reply = krx_openapi_probe.call(scorer_path(), os.getenv(krx_openapi_probe.KEY_NAME, ''), state['day'])
    rows = (reply.get('data') or {}).get('OutBlock_1') if reply.get('ok') else None
    cands = screen(rows)
    print(json.dumps(dict(stage='screen', day=state['day'], krx_rows=len(rows or []), candidates=len(cands)),
                     ensure_ascii=False))
    return {'candidates': cands}


def scorer_path() -> str:
    """KRX 유가증권 일별매매정보 경로(score_korea20_agent 와 같은 서비스)."""
    return '/svc/apis/sto/stk_bydd_trd'


def route_after_screen(state: AgentState) -> str:
    """분기: 후보가 없으면 'none'(요약만), 있으면 'collect'."""
    return 'collect' if state.get('candidates') else 'none'


def collect_node(state: AgentState) -> dict:
    """후보마다 DART 실적·KIS 일봉·현재가 상태·최근 1년 희석 공시를 모은다. 실패는 하드 제외 사유로 남긴다."""
    from stock_agent import dart_corp_codes
    from stock_agent.collect_krx_dart_history_agent import parse_corp_table
    key = os.getenv('DART_API_KEY', '')
    payload = dart_corp_codes.fetch_corp_code_zip(key)
    corp_by_stock = {s: c for s, c, _n in parse_corp_table(payload)} if payload.startswith(b'PK') else {}
    client = scorer._client()
    end = datetime.strptime(state['day'], '%Y%m%d').date()
    out = []
    for cand in state['candidates']:
        c = dict(cand, flags=[])
        corp = corp_by_stock.get(cand['code'])
        try:
            if not corp:
                raise LookupError('DART corp_code 미확인')
            c.update(scorer.collect(client, key, cand['code'], corp))
            route, tr_id = scorer.SETTINGS['kis_routes']['KR_PRICE']
            output = scorer.kis_get(client, route, dict(FID_COND_MRKT_DIV_CODE='J', FID_INPUT_ISCD=cand['code']),
                                    tr_id).get('output') or {}
            c['flags'] += status_flags(output)
            notice = scorer.dart('list.json', dict(crtfc_key=key, corp_code=corp, pblntf_ty='B', page_count=100,
                                                   bgn_de=(end - timedelta(days=365)).strftime('%Y%m%d'),
                                                   end_de=end.strftime('%Y%m%d')))
            if notice.get('status') not in ('000', '013'):
                c['flags'].append('유상증자·CB/BW 공시 조회 미확인')
            elif dilution_count(notice.get('list')) >= 2:
                c['flags'].append('최근 1년 유상증자·CB/BW 결정 2건 이상')
        except Exception as exc:   # 실패는 숫자를 지어내지 않고 제외 사유로 남긴다
            c['flags'].append(f'조회 실패({type(exc).__name__})')
        out.append(c)
    return {'candidates': out}


def score_node(state: AgentState) -> dict:
    """KODEX200 일봉을 기준으로 후보를 채점한다."""
    bench = scorer.fetch_bars(scorer._client(), scorer.BENCH)
    return {'scored': [score_b(c, bench, state.get('per_median')) for c in state['candidates']]}


def summarize_node(state: AgentState) -> dict:
    """통과·관찰 후보를 고르고 결과 JSON 을 남긴다(bars 같은 큰 값은 뺀다)."""
    passed, watch = select(state.get('scored') or [])
    slim = lambda s: {k: v for k, v in s.items() if k not in ('bars', 'revenue', 'operating')}  # noqa: E731
    result = dict(status='완료', day=state['day'], candidates=len(state.get('candidates') or []),
                  picks=[slim(s) for s in passed], watch=[slim(s) for s in watch],
                  rules=dict(budget=BUDGET, cap_per_stock=CAP_PER_STOCK, risk_per_stock=RISK_PER_STOCK, pass_line=PASS_B,
                             price_range=PRICE_RANGE))
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / f"result_{state['day']}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str),
                                                          encoding='utf-8')
    print(json.dumps(dict(stage='small_budget', passed=len(passed), watch=len(watch)), ensure_ascii=False))
    return {'result': result}


# 키 확인 → (키 없음 | KRX 후보 → (없음: 요약 | 수집 → 채점 → 요약)) 으로 분기한다.
def build_app(conn):
    """B 선별 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 두 곳: check_keys 뒤(키 없음 종료), screen_krx 뒤(후보 없으면 요약으로 바로).
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_keys', keys_node)
    workflow.add_node('report_missing_keys', missing_node)
    workflow.add_node('screen_krx', screen_node)
    workflow.add_node('collect_candidates', collect_node)
    workflow.add_node('score_candidates', score_node)
    workflow.add_node('summarize', summarize_node)
    workflow.set_entry_point('check_keys')
    workflow.add_conditional_edges('check_keys', route_after_keys, {'missing': 'report_missing_keys', 'run': 'screen_krx'})
    workflow.add_edge('report_missing_keys', END)
    workflow.add_conditional_edges('screen_krx', route_after_screen, {'none': 'summarize', 'collect': 'collect_candidates'})
    workflow.add_edge('collect_candidates', 'score_candidates')
    workflow.add_edge('score_candidates', 'summarize')
    workflow.add_edge('summarize', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main(day: str | None = None, per_median: float | None = None) -> dict:
    """그래프를 한 번 실행한다. day 를 안 주면 어제(KST)를 기준일로 쓴다(휴장이면 KRX 행 0 → 후보 없음)."""
    day = day or (datetime.now(KST).date() - timedelta(days=1)).strftime('%Y%m%d')
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = {'configurable': {'thread_id': f'small-{uuid4()}'}}
    with closing(sqlite3.connect(STATE_DIR / 'checkpoints.sqlite', check_same_thread=False)) as conn:
        result = build_app(conn).invoke({'day': day, 'per_median': per_median}, config)
    return result.get('result') or {}


if __name__ == '__main__':
    print(json.dumps(main(), ensure_ascii=False, default=str))
