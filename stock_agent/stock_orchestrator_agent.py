# =============================================================================
# File Name   : stock_agent/stock_orchestrator_agent.py
# Purpose     : 주식 에이전트들을 한 번에 묶어 실행하는 오케스트레이터 LangGraph 에이전트
# Author      : PARK HEAKYU
# Created     : 2026-12-13
# Description : 한국 채점(KIS·DART·KRX) → A 기준 판정(하드 제외 확인 상태 표시) → 보유 종목 점검
#               → (주 1회) 채점표 백테스트 → 보고서 → DB 3중 저장 → 텔레그램 발송.
#               기존 에이전트의 main() 과 함수를 불러 쓰고 채점·조회 로직은 복제하지 않는다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261213 | Claude | 신규 작성(사용자 요청: 에이전트들을 합치는 에이전트)
# 20261213 | Claude | 사용자 요청: 결과를 텔레그램으로 보내고 DB 3중 저장(stock_orchestrator_report).
#                     등록은 register_stock_orchestrator_object_agent.py, 저장은 korea_daily_report_agent.save_triple 재사용.
# 20261213 | Claude | 사용자 요청: 보유 점검에 미국 시세(KIS 해외 일봉)·환율(KIS 해외 현재가상세 t_rate)과
#                     규칙 판정(보유/축소 검토/정리 검토, 20·50일선)·조치 조건 확인을 추가.
#                     환율 출처 근거: https://algolab.co.kr/blog/kis-api-overseas-price-hhdfs00000300-2026
# 20261213 | Claude | 사용자 요청: 조치 조건 자동 조회. 조회는 도메인 에이전트에 두고 여기서는 판정만 한다.
#                     iM금융지주 순이익 추이 = korea_daily_report_agent.fetch_net_income_trend (DART),
#                     킴코 리얼티 주당 FFO·임대율 = global_stock_agent.fetch_reit_ffo_occupancy (SEC EDGAR).
#                     문구 판정은 im_condition_note / kim_condition_note.
# 20261213 | Claude | 사용자 요청: 메일용 상세 보고서(HTML) 노드 build_email 추가. 텔레그램보다 자세한 근거·조치 조건,
#                     근거는 메일 아래쪽, '오늘의 주식 공부' 1주제(common_function.web_search 로 참고 링크).
#                     결과 파일 logs/stock_orchestrator_agent/email_YYYY-MM-DD.html — 예약 작업이 Gmail 로 옮긴다.
#                     judge_holding 이 판정에 쓴 종가·20일선·50일선 값을 holdings[*].ma 에 남긴다.
# 20261213 | Claude | 공부 참고 링크 품질 필터: SNS 도메인 제외(is_sns), 요약 마크다운 잔재 제거(clean_snippet).
# 20261213 | Claude | 사용자 요청: 메일 마지막 근거에 A(7)·B(8)·C(8) 항목별 근거(연구·실무 출처, 검증 상태)와
#                     배점 검증 계획·한계 표를 싣는다(ITEM_EVIDENCE, VALIDATION_PLAN, evidence_section_html).
#                     score_weight_validation_agent 결과 JSON 이 있으면 항목별 앞 기간 t-값·데이터 배점을 함께 표시.
# 20261213 | Claude | 사용자 요청("근거에 빠졌어, 그런 거 다 넣어"): 항목마다 '비교 기준·계산 방법·한계' 열(ITEM_BASIS)과
#                     오늘 가치 비교 기준(KODEX200 상위30 PER 중앙값, 채점 결과에서 역산 — value_pool_note)을 추가.
# =============================================================================
"""주식 오케스트레이터 에이전트 (채점 → 판정 → 보유 점검 → 보고서 → 3중 저장 → 텔레그램).

왜 만드나
- 지금은 채점(score_korea20_agent)·보고서(korea_daily_report_agent)·백테스트(score_backtest_korea20_agent)가
  따로 돌고, A 판정·보유 점검·메일 작성은 매일 예약 작업 프롬프트가 손으로 잇는다. 날마다 해석이 달라질 수 있다.
- 이 에이전트가 같은 기준으로 한 번에 처리하면, 예약 작업은 이 파일 하나만 실행하고 출력만 옮기면 된다.

재사용 (로직 복제 금지)
- 채점          : stock_agent.score_korea20_agent.main()  (KIS 일봉·현재가, DART 3분기, KRX 종가 대조 포함)
- 백테스트      : stock_agent.score_backtest_korea20_agent.main()  (주 1회만)
- 국내 일봉     : score_korea20_agent.fetch_bars() / _client()  (보유 종목 중 채점 20종목 밖의 국내 종목 시세)
- 텔레그램 발송 : korea_daily_report_agent.send_report()  (common_function.send_telegram_message 사용)
- 3중 저장      : korea_daily_report_agent.save_triple(document, COLLECTION, OBJECT_CODE, PROGRAM_ID)
                  (sp_execution_history + MongoDB 문서 + sp_object_execution_link, MariaMongoWriteService)
- 메일          : 서버에는 메일 발송 함수가 없다(2026-12-13 source_search 확인). 메일은 Claude 예약 작업이
                  이 에이전트의 표준출력(보고서 본문)을 Gmail 로 옮겨 보낸다.

LangGraph 구성 (build_app 참고)
    check_keys ─┬─(키 없음)→ report_missing_keys → END
                └─(키 있음)→ score_korea → judge_pick_a → check_holdings ─┬─(주 1회)→ run_backtest ─┐
                                                                          └─(그 외)─────────────────┴→ build_report
    build_report → build_email(메일용 상세 HTML 파일 + 오늘의 주식 공부)
    build_email ──┬─(SAVE_TO_DB=True)  → save_triple ─┬─(SEND_TELEGRAM=True) → send_telegram → END
                  │                                    └─(False) → END
                  ├─(저장 끔·발송 켬) → send_telegram → END
                  └─(둘 다 끔: 미리보기) → END

안전 원칙
- 저장·발송은 상수 SAVE_TO_DB / SEND_TELEGRAM 으로 켠다(실행기가 argv 를 넘기지 못해도 동작). 2026-12-13 둘 다 True.
- 저장이 실패하면 발송하지 않는다(발송은 됐는데 기록이 없으면 다음 실행에서 중복 발송되기 때문).
- 같은 날 두 번 발송하지 않는다(logs/stock_orchestrator_agent/sent_YYYY-MM-DD.json 표식 + 문서의 sent_message_ids).
- ★ 3중 저장 전에 register_stock_orchestrator_object_agent.py 로 컬렉션 Object 를 등록해야 한다.
  미등록이면 save_triple 이 'sp_object 등록이 먼저 필요하다' 로 멈추고 발송도 하지 않는다.
- 주문·매매 기능은 없다. 인증키는 존재 여부(True/False)만 출력한다.
- 하드 제외(pick-stocks 2-2: 계속기업·감사의견·FCF 3년·차환위험)는 자료를 아직 받지 못해 '미확인'으로 표시한다.
  그래서 75점 이상은 '조건부 통과'이며 확정 선정이 아니다.
- 리서치이며 수익 보장·매매 권유가 아니다.

보유 종목 점검 (check_holdings)
- 시세: 국내 KIS 국내 일봉(scorer.fetch_bars), 미국 KIS 해외 일봉(config kis_routes 'US', 수정주가 MODP=1).
- 환율: KIS 해외주식 현재가상세(kis_routes 'US_PRICE_DETAIL', HHDFS76200200) 응답의 t_rate(당일환율).
  못 받으면 미국 종목의 원화 비중은 '환율 미확인'으로 둔다(손익률은 달러 기준이라 계산된다).
- 규칙 판정(judge_holding): 원래 투자 논리는 자동 평가하지 않는다. 가격 추세 규칙만 적용한다.
    정리 검토 = 종가가 '하락하는' 50일선 아래 / 축소 검토 = 종가 20일선 이탈 / 그 외 보유.
    수익 50% 이상이면 스킬 3-1(일부 이익 실현·안전선 상향) 점검 문구를 덧붙인다. 손실만으로 정리를 권하지 않는다.
- 조치 조건(condition_notes): 조회는 도메인 에이전트 함수를 부르고, 여기서는 사용자 조건대로 판정 문구만 만든다.
    LG유플러스 : 채점 결과 '수요'(DART 매출 증가율) ≥ 0 이면 매출 회복 확인.
    iM금융지주 : korea_daily_report_agent.fetch_net_income_trend — 최근 보고서 2건의 누적 순이익 전년 대비가
                 모두 감소면 '감소 지속(비중 축소 검토 조건 충족)'.
    킴코 리얼티: global_stock_agent.fetch_reit_ffo_occupancy — 최근 실적 보도자료 2건(직전 분기 대비)에서
                 주당 FFO 와 임대율이 함께 내려가면 '동반 하락(조건 충족)'. SEC_USER_AGENT 미설정이면 '미확인'.
    조회가 실패하면 '미확인'과 이유를 적는다(지어내지 않는다).
"""
from __future__ import annotations

import html
import json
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

# 원본 채점 에이전트를 import 하면 KIS·DART·KRX 키 이름이 환경변수로 올라온다(값은 출력하지 않는다).
from stock_agent import score_korea20_agent as scorer  # noqa: E402
from stock_agent import krx_openapi_probe  # noqa: E402

KST = ZoneInfo('Asia/Seoul')
STATE_DIR = ROOT / 'logs' / 'stock_orchestrator_agent'      # 체크포인트·발송 표식·백테스트 표식
HOLDINGS_FILE = ROOT / 'stock_agent' / 'holdings.json'       # 보유 종목 목록(사용자 관리)

# ---------------------------------------------------------------------------
# 운용 플래그·기준값 (상수로 둔다 — 실행기가 argv 를 넘기지 못하기 때문)
# ---------------------------------------------------------------------------
SAVE_TO_DB = True          # True 면 3중 저장(2026-12-13 사용자 요청). 등록 에이전트 실행이 먼저 필요.
SEND_TELEGRAM = True       # True 면 텔레그램 발송(2026-12-13 사용자 요청). 하루 1회.
BACKTEST_WEEKDAY = 0       # 백테스트 요일(0=월). 주 1회만 돈다(5~10분 걸림).
# 3중 저장 대상. register_stock_orchestrator_object_agent.py 의 값과 반드시 같아야 한다.
COLLECTION = 'stock_orchestrator_report'
OBJECT_CODE = 'MONGODB_STOCK_ORCHESTRATOR_REPORT'
PROGRAM_ID = 'STOCK_ORCHESTRATOR_REPORT'
PASS_A = 75                # pick-stocks: 요청 건수 2개 이상이면 75점
MAX_A = 5                  # A 최대 선정 건수
MONTHLY_BUDGET = 1_000_000 # A 월 투자금 기본값(실제 금액 미확인)
CONCENTRATION_WARN = 25.0  # 단일 종목 계좌 비중 경고선(%)
CHUNK_LIMIT = 3800         # 텔레그램 1건 길이 여유값(korea_daily_report_agent 와 같다)
FINANCIAL_CODES = {code for code, _n, _c, fin in scorer.TARGETS if fin}
HARD_EXCLUSION_UNCHECKED = '하드 제외 미확인(계속기업·감사의견·FCF 3년·차환위험)'
IM_STOCK_CODE = '139130'   # iM금융지주 (holdings.json code)
KIM_CIK = '0000879101'     # 킴코 리얼티 SEC CIK (2026-12-13 8-K URL 로 확인)
EVIDENCE_TOP = 5           # 메일 근거 표에 7항목 근거를 싣는 상위 종목 수

# '오늘의 주식 공부' 주제. 날짜(ordinal) 순서로 하루 1개씩 돌아간다(2026-12-13 사용자: "용어도 좋고 뭐든지").
# (용어, 한 줄 정의, 이 보고서에서 쓰는 곳). 정의는 일반 교과서 수준의 안정된 지식이고,
# 참고 링크는 실행할 때 common_function.web_search 로 찾는다(못 찾으면 '웹 검색 불가'로 표시).
# 용어뿐 아니라 함께 보는 법·매매 원칙·공시 읽는 법 같은 주제도 섞는다.
LEARNING_TOPICS = (
    ('PER(주가수익비율)', '주가 ÷ 주당순이익. 회사가 버는 이익의 몇 배에 주가가 거래되는지 보여 준다. '
     '낮을수록 이익 대비 싸지만, 성장성·업종이 다르면 단순 비교가 어렵다.', 'A 선별의 가치 20점(동종 중앙값 대비 할인율)'),
    ('PBR(주가순자산비율)', '주가 ÷ 주당순자산. 1보다 낮으면 장부상 자산가치보다 싸게 거래된다는 뜻이다. '
     '은행처럼 자산이 핵심인 업종에서 특히 많이 본다.', '금융지주의 가치 점수'),
    ('ROE(자기자본이익률)', '순이익 ÷ 자기자본. 주주가 맡긴 돈으로 1년에 얼마를 벌었는지다. '
     'PBR과 함께 보면 "싸면서 돈을 잘 버는지"를 판단할 수 있다.', '금융업 대체 지표(PBR 대비 ROE)'),
    ('이동평균선(20일·50일)', '최근 N거래일 종가의 평균. 종가가 상승하는 이동평균선 위면 추세가 살아 있고, '
     '하락하는 선 아래면 약세로 본다.', '보유 종목 판정(보유/축소 검토/정리 검토)'),
    ('상대강도', '같은 기간 종목 수익률에서 지수 수익률을 뺀 값. 시장보다 강하게 오르는 종목이 '
     '이후에도 강한 경향(모멘텀)을 이용한다.', 'A 선별 상대강도 10점(63거래일, KODEX200 대비)'),
    ('손익비', '목표 수익 ÷ 손절까지의 손실. 2:1 이상이면 승률이 50%보다 낮아도 기대값이 플러스가 될 수 있다.',
     '소액 선별의 하드 제외(2:1 미만 제외)'),
    ('ATR(평균 실제 변동폭)', '하루 평균 가격 변동폭. 손절가를 변동성에 맞춰(예: 진입가 − 2×ATR) 정할 때 쓴다.',
     '소액 선별의 무효화가·수량 계산'),
    ('배당수익률', '주당 배당금 ÷ 주가. 높아도 배당이 이익·현금흐름으로 뒷받침되는지 함께 봐야 한다.',
     'A 선별 주주환원 10점'),
    ('영업현금흐름', '본업에서 실제로 들어온 현금. 이익은 나는데 현금이 안 들어오면 이익의 질을 의심한다.',
     'A 선별 재무 15점(영업현금흐름 ÷ 매출)'),
    ('FFO(리츠 운영자금)', '리츠 순이익에 부동산 감가상각 등을 더한 현금성 이익. 리츠의 배당 여력을 볼 때 쓴다.',
     '킴코 리얼티 조치 조건(주당 FFO·임대율)'),
    ('CET1(보통주자본비율)', '은행의 보통주자본 ÷ 위험가중자산. 높을수록 손실을 견디는 힘이 크고 배당·자사주 여력이 있다.',
     '은행지주(하나금융·iM금융) 점검'),
    ('분산과 집중 위험', '한 종목 비중이 크면 그 종목 하락이 계좌 전체를 흔든다. 같은 위험 요인(금리·환율)에 '
     '묶인 종목은 업종이 달라도 함께 움직일 수 있다.', '보유 점검의 25% 초과 경고·은행지주 합산 비중'),
    ('PER·PBR 함께 보기', 'PER은 이익 대비, PBR은 자산 대비 가격이다. PBR ÷ PER = ROE 이므로, 같은 PBR이라도 '
     'PER이 낮으면 돈을 더 잘 버는 회사다. 둘 다 낮은데 이익이 줄고 있다면 "싼 데는 이유가 있는" 함정일 수 있다.',
     'A 선별 가치 점수(제조업 PER, 금융 PBR)'),
    ('손절 원칙', '살 때 "틀렸다고 인정할 가격"을 먼저 정하고, 그 가격에 닿으면 미루지 않고 판다. '
     '손절 폭을 정해야 한 번에 얼마를 살지(수량)도 정할 수 있다.', '보유 점검의 정리 검토·소액 선별 무효화가'),
    ('분할 매수와 물타기의 차이', '분할 매수는 사기 전에 정한 계획대로 나눠 사는 것이고, 물타기는 손실이 난 뒤 '
     '평단을 낮추려고 계획에 없던 추가 매수를 하는 것이다. 물타기는 틀린 판단의 크기를 키운다.',
     'A 선별 첫 진입 1/4~1/2, 추가 매수는 수익 중일 때만'),
    ('실적 공시 읽는 법(DART)', '분기·반기·사업보고서의 매출·영업이익·당기순이익을 전년 같은 기간과 비교한다. '
     '누적(1~3분기 합)과 해당 분기 단독 숫자를 구분해서 봐야 한다.', 'A 선별 수요·이익 점수, iM금융지주 순이익 추이'),
    ('미국 주식과 환율', '미국 주식의 원화 수익률 = 달러 기준 수익률 + 환율 변화. 주가가 그대로여도 '
     '원화가 강해지면 원화 평가액은 줄어든다.', '보유 점검의 미국 종목 원화 비중(KIS 환율 t_rate)'),
    ('ETF와 개별 종목', 'ETF는 여러 종목을 한 번에 담아 한 회사의 사고 위험을 줄이고, 개별 종목은 분석이 맞으면 '
     '더 크게 벌 수 있지만 그만큼 위험이 크다. SPY는 S&P500 지수를 따라가는 ETF다.', '보유 종목 SPY·SCHD'),
    ('배당과 세금', '국내에서 받는 배당은 배당소득세(지방세 포함 15.4%)가 원천징수되고, 미국 주식 배당은 미국에서 '
     '15%가 원천징수된다. 계좌 종류(일반·ISA·연금)에 따라 달라지니 실제 조건은 증권사에서 확인한다.', '하나금융지주 배당 6,990원'),
)

# --- 메일 마지막 '항목별 근거' (2026-12-13 사용자 요청) --------------------------------------------
# (항목, 배점/기준, 무엇을 보나, 근거 요약, [(출처 제목, URL)], 검증 키)
# - 근거 요약은 해당 연구·자료가 '방향'을 뒷받침한다는 뜻이다. 배점 숫자 자체는 사람이 정한 값이며
#   score_weight_validation_agent(앞 기간 IC t ≥ 3, 뒤 기간 같은 부호, 비용 차감 후 초과수익)로 검증한다.
# - 검증 키는 score_weight_validation_agent 의 항목 이름. None 이면 그 에이전트로 검증하지 않는 항목.
_JF = 'https://doi.org/10.1111/j.1540-6261.'
ITEM_EVIDENCE = {
    'A. 일반 선별 (7개 항목, 100점)': [
        ('수요(매출 증가율)', '15점', 'DART 매출액 전년 동기 누계 대비', '실적 발표 뒤 이익 서프라이즈 방향으로 주가가 계속 움직이는 현상(실적 모멘텀).',
         [('Bernard & Thomas (1989) Post-Earnings-Announcement Drift', 'https://doi.org/10.2307/2491062')], 'demand'),
        ('이익(영업이익 증가율)', '20점', 'DART 영업이익 전년 동기 누계 대비', '수익성이 높은 기업이 장기 초과수익(수익성 팩터).',
         [('Novy-Marx (2013) The Other Side of Value', 'https://doi.org/10.1016/j.jfineco.2013.01.003'),
          ('Fama & French (2015) Five-Factor Model', 'https://doi.org/10.1016/j.jfineco.2014.10.010')], 'profit'),
        ('가치(PER·PBR 할인)', '20점', '가치 비교 모집단(KRX 시총 상위 200) 중앙값 대비 PER(금융 PBR) 할인율', '싼 주식(가치)이 장기 초과수익. 한국에서도 가치가 수익률 설명 요인에 포함.',
         [('Fama & French (2015)', 'https://doi.org/10.1016/j.jfineco.2014.10.010'),
          ('김태혁 (2017) 한국 주식 수익률 횡단면 분석', 'https://scholar.kyobobook.co.kr/article/detail/4010027701947')], 'value_ep'),
        ('재무(영업현금흐름/매출)', '15점', 'DART 영업활동현금흐름 ÷ 매출액', '현금이 뒷받침되지 않는 이익(발생액)이 큰 기업은 이후 수익률이 낮다.',
         [('Sloan (1996) Accruals and Cash Flows', 'https://www.jstor.org/stable/248290')], 'finance'),
        ('환원(배당수익률)', '10점', 'DART 주당 현금배당 ÷ 종가', '배당·자사주를 합친 주주환원 수익률이 이후 수익률을 예측.',
         [('Boudoukh et al. (2007) Measuring Payout Yield', _JF + '2007.01224.x')], 'payout'),
        ('상대강도(63일)', '10점', '63거래일 종목 수익률 − KODEX200 수익률', '최근 3~12개월 강한 종목이 이후에도 강한 경향(모멘텀).',
         [('Jegadeesh & Titman (1993) Returns to Buying Winners', _JF + '1993.tb04702.x')], 'relative'),
        ('매수시점(돌파·거래량)', '10점', 'min(종가/20일 고점, 거래량/20일 평균)', '기술적 매매 규칙은 연구 결과가 엇갈리고 비용을 빼면 효과가 약하다는 결과가 많다(근거 약함).',
         [('Park & Irwin (2007) Profitability of Technical Analysis', 'https://doi.org/10.1111/j.1467-6419.2007.00519.x')], 'entry'),
    ],
    'B. 소액 선별 (8개 항목, 100점)': [
        ('추세·상대강도', '20점', '20·50일선 위·50일선 상승·3/6/12개월 상대강도', '이동평균 규칙과 모멘텀의 초과수익.',
         [('Brock, Lakonishok & LeBaron (1992) Simple Technical Trading Rules', _JF + '1992.tb04681.x'),
          ('Jegadeesh & Titman (1993)', _JF + '1993.tb04702.x')], 'trend'),
        ('진입 품질(신고가 돌파)', '15점', '20일 신고가·수렴 후 돌파·눌림목', '52주 고점 근처 종목이 이후 강한 경향(고점 근접 효과).',
         [('George & Hwang (2004) The 52-Week High and Momentum', _JF + '2004.00695.x')], 'breakout'),
        ('손익비', '15점', '목표 수익 ÷ 손절까지 손실(2:1 미만 제외)', '실무 자금관리 원칙. 수익 예측력에 대한 학술 근거는 없다(미검증).', [], None),
        ('이익 개선', '15점', '최근 분기 매출·영업이익 증가', 'A의 수요·이익과 같은 근거.',
         [('Novy-Marx (2013)', 'https://doi.org/10.1016/j.jfineco.2013.01.003')], 'profit'),
        ('재무', '10점', '영업현금흐름·부채', 'A의 재무와 같은 근거.', [('Sloan (1996)', 'https://www.jstor.org/stable/248290')], 'finance'),
        ('밸류에이션', '10점', 'PER·PBR 과도 여부', 'A의 가치와 같은 근거.',
         [('Fama & French (2015)', 'https://doi.org/10.1016/j.jfineco.2014.10.010')], 'value_ep'),
        ('소액 적합성·유동성', '10점', '배분 금액으로 매수 가능·20일 평균 거래대금', '원하는 가격에 사고팔 수 있는지(체결 비용)의 문제. 수익 측면에서는 오히려 비유동 종목에 프리미엄이 있다는 연구가 있다.',
         [('Amihud (2002) Illiquidity and Stock Returns', 'https://doi.org/10.1016/S1386-4181(01)00024-6')], 'liquidity'),
        ('변동성', '5점', '2×ATR(20일) ÷ 종가 ≤ 15%', '변동성이 낮은 종목의 위험 대비 수익이 더 좋았다는 연구(저변동성 이상현상).',
         [('Ang et al. (2006) Cross-Section of Volatility', _JF + '2006.00836.x')], 'low_vol'),
    ],
    'C. 보유 종목 점검과 조치 조건 (8개 항목)': [
        ('정리 검토: 하락하는 50일선 아래', '규칙', '종가 < 50일선 이고 50일선이 10거래일 전보다 낮음', '이동평균 아래 구간을 피하는 추세 규칙.',
         [('Brock, Lakonishok & LeBaron (1992)', _JF + '1992.tb04681.x')], None),
        ('축소 검토: 20일선 이탈', '규칙', '종가 < 20일선', '같은 이동평균 규칙의 단기판. 기준(20일)은 실무 관행(미검증).',
         [('Brock, Lakonishok & LeBaron (1992)', _JF + '1992.tb04681.x')], None),
        ('수익 50% 이상: 이익 실현·안전선', '규칙', '손익률 ≥ 50%', '손절·추적 손절 규칙이 추세가 이어지는 시장에서 손실을 줄인다는 연구. 50% 기준은 실무 값(미검증).',
         [('Kaminski & Lo (2014) When Do Stop-Loss Rules Stop Losses?', 'https://doi.org/10.1016/j.finmar.2013.07.001')], None),
        ('단일 종목 비중 25% 초과 경고', '25%', '종목 평가액 ÷ 두 계좌 합계', '분산으로 같은 기대수익에서 위험을 줄인다. 25%는 실무 값(미검증).',
         [('Markowitz (1952) Portfolio Selection', 'https://doi.org/10.2307/2975974')], None),
        ('은행지주 합산 비중', '표시', '하나금융지주 + iM금융지주 비중 합', '업종이 다르게 보여도 같은 위험 요인(금리·경기)에 묶이면 함께 움직인다.',
         [('Markowitz (1952)', 'https://doi.org/10.2307/2975974')], None),
        ('iM금융지주: 순이익 감소 지속', '사용자 조건', 'DART 연결 당기순이익 누계, 최근 보고서 2건 전년 대비', '원래 투자 논리(이익)가 깨졌는지 확인. 은행 자본 여력은 CET1 로 보완해야 한다(미조회).',
         [('BIS Basel III (CET1)', 'https://www.bis.org/bcbs/basel3.htm')], None),
        ('킴코 리얼티: FFO·임대율 동반 하락', '사용자 조건', 'SEC 실적 8-K 보도자료 직전 분기 대비', '리츠는 순이익보다 FFO(운영자금)로 배당 여력을 본다.',
         [('Kimco 2026 3분기 보도자료(SEC 8-K Ex.99.1)',
           'https://www.sec.gov/Archives/edgar/data/0000879101/000119312526436941/kim-ex99_1.htm')], None),
        ('LG유플러스: 매출 회복 확인', '사용자 조건', 'DART 매출액 전년 동기 누계 대비 ≥ 0', 'A 수요 항목과 같은 실적 모멘텀 근거.',
         [('Bernard & Thomas (1989)', 'https://doi.org/10.2307/2491062')], None),
    ],
}

# 항목별 '비교 기준·계산 방법·한계'(2026-12-13 사용자 요청: 근거에 빠진 기준값·출처·한계를 모두 적는다).
# 키는 ITEM_EVIDENCE 의 항목 이름과 같아야 한다(tests/test_orchestrator_email.py 가 검사).
ITEM_BASIS = {
    # A — score_korea20_agent 가 매일 계산(한국 20종목, KIS·DART·KRX)
    '수요(매출 증가율)': 'DART 2026 3분기보고서(11014) 연결 매출액 당기 누계 ÷ 전기 누계 − 1. 구간 0/3/6/10/20% → 0~15점. '
                   '금융지주는 순이자이익+순수수료이익 증가율이 기준이나 값을 못 받아 0점(미확인).',
    '이익(영업이익 증가율)': '같은 보고서 영업이익 누계 증가율(전기 양수만). 구간 0/5/10/15/25% → 0~20점. 금융지주는 지배주주순이익 기준(미확인 시 0점).',
    '가치(PER·PBR 할인)': '비교 기준 = KRX 유가증권 시가총액 상위 200종목(보통주, 스팩·리츠 제외 — KOSPI200 근사, 공식 구성 아님)의 PER 중앙값'
                     '(금융 3사는 PBR 중앙값). 200종목은 KRX 공식 Open API stk_bydd_trd 의 MKTCAP 으로 고르고, 종목별 PER·PBR 은 KIS 현재가 API 로 받는다. '
                     'KRX 조회가 실패한 날은 예전 기준(KODEX200 상위 30종목 — KIS ETF 구성종목 API 는 연속조회가 안 돼 30종목만 줌, 2026-12-13 확인)으로 '
                     '대신하고 근거 출처에 표시한다. 업종 중앙값 아님. 할인율 = (중앙값 − 종목 PER) ÷ 중앙값. 구간 −10/0/10/20/30% → 0~20점. '
                     '배점 검증(score_weight_validation_agent)은 그날 유가증권 모집단 중앙값과 E/P·B/P 순위를 쓴다.',
    '재무(영업현금흐름/매출)': 'DART fnlttSinglAcntAll 연결 영업활동현금흐름 누계 ÷ 같은 기간 매출액. 구간 0/5/10/15/25% → 0~15점. 금융지주는 CET1 기준이나 미조회(0점).',
    '환원(배당수익률)': 'DART 2025 사업보고서(11011) 보통주 주당 현금배당 ÷ KIS 전 거래일 종가. 자사주 매입·소각은 아직 반영 안 함(한계). 구간 0.01/1/2/3/5% → 0~10점.',
    '상대강도(63일)': 'KIS 일봉 63거래일 종목 수익률 − 같은 기간 KODEX200(069500) 수익률(%p). 지수 API 가 허용 경로가 아니라 ETF 로 대신. 구간 −10/−5/0/5/10 → 0~10점.',
    '매수시점(돌파·거래량)': 'min(종가 ÷ 직전 20일 고점, 당일 거래량 ÷ 직전 20일 평균)×100. 구간 90/95/98/100/103 → 0~10점. '
                       '스킬 2-7 의 MACD 0선·OBV 신호는 계산하지 않는다(미구현).',
    # B — 2026-12-13 small_budget_agent.py 로 구현(후보: KRX 유가증권 5천~1만6천원·시총 1,000억원↑·거래대금 10억원↑ 상위 25).
    '추세·상대강도': '[63일 상대강도>0(KODEX200 대비), 종가>20일선, 20일선 상승, 종가>50일선, 50일선 상승] 충족 수×4. 스킬의 6·12개월 상대강도는 일봉 70개라 계산 못 함(미확인).',
    '진입 품질(신고가 돌파)': '20일 종가 신고가 또는 20일선 ±2% 눌림목 반등, 거래량 ≥ 20일 평균이면 15·아니면 10, 25일 이격도 115 이상이면 최대 5.',
    '손익비': '목표 = 종가 + 20일 박스 높이, 손실 = 2×ATR(20일). 3 이상 15점, 2.5~3 11점, 2~2.5 7점, 2 미만 하드 제외. 목표가 방식은 자체 가정(검증 전).',
    '이익 개선': '스킬 기준: 최근 분기 매출·영업이익 증가 추세와 확인된 촉매. A 의 DART 값과 같은 자료.',
    '재무': '스킬 기준: 양의 영업현금흐름, 감당 가능한 부채, 희석 제한. 금융업은 BIS·K-ICS·NCR 로 대체(미조회).',
    '밸류에이션': '스킬 기준: PER·PBR·EV/FCF 가 동종·자기 과거 대비 과도하지 않음. 동종 기준은 A 와 같은 가치 비교 모집단(KRX 시총 상위 200, 업종 중앙값 아님) 한계.',
    '소액 적합성·유동성': '스킬 기준: 종목당 상한 min(35%, 100%÷3)×50만원 ≈ 166,666원으로 1주 이상, 20일 평균 거래대금 10억원 이상(하드 제외 기준).',
    '변동성': '스킬 기준: 2×ATR(20일) ÷ 진입가 ≤ 15%. ATR 은 KIS 일봉 고가·저가·전일 종가로 계산.',
    # C — 보유 점검(holdings.json 2026-12-13 캡처 기준)
    '정리 검토: 하락하는 50일선 아래': '국내 KIS 일봉(FID_ORG_ADJ_PRC=0), 미국 KIS 해외 일봉(MODP=1 수정주가). 최근 70개 봉, 60개 미만이면 판정 보류.',
    '축소 검토: 20일선 이탈': '같은 일봉의 최근 20개 종가 평균.',
    '수익 50% 이상: 이익 실현·안전선': '손익률 = 현재가 ÷ 평균단가 − 1(통화별, 환율 영향 제외). 평균단가는 holdings.json(사용자 캡처).',
    '단일 종목 비중 25% 초과 경고': '분모 = 두 계좌 합계 6,085,279원(2026-12-13 캡처, 고정값 — 매일 갱신 안 됨). 미국 종목은 KIS 해외 현재가상세 t_rate 환율로 원화 환산.',
    '은행지주 합산 비중': '하나금융지주(086790) + iM금융지주(139130) 비중 합. KB금융·신한지주는 미보유라 제외.',
    'iM금융지주: 순이익 감소 지속': 'DART 고유번호를 corpCode.xml 로 찾고 fnlttSinglAcnt 연결 당기순이익(비지배지분 포함) 누계를 씀 — 기사 속 지배주주 순이익(4,163억원)과 다를 수 있음.',
    '킴코 리얼티: FFO·임대율 동반 하락': 'SEC submissions API(CIK 0000879101) → 실적 8-K(Item 2.02) → Ex.99.1 에서 "FFO was …, or $X per diluted share" 문장과 '
                              '"portfolio occupancy …%"를 읽음. 직전 분기 보도자료와 비교(계절성 미보정).',
    'LG유플러스: 매출 회복 확인': 'A 수요 항목 값(DART 3분기 누적 매출 증가율) ≥ 0 이면 회복 확인.',
}


def value_pool_note(results: list[dict]) -> str:
    """오늘 가치 비교 기준(실제 쓴 모집단의 PER 중앙값)을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). 못 구하면 '미확인'.

    모집단 이름은 가치 근거의 출처 문구('… + <모집단> 중앙값(…)')에서 읽는다(2026-12-13 KRX 200 교체).
    """
    for r in results or []:
        ev = next((e for e in r.get('evidence') or [] if e.get('항목') == '가치'), None) or {}
        disc, per = ev.get('값'), r.get('per')
        if r.get('stock') not in FINANCIAL_CODES and isinstance(disc, (int, float)) and per and disc < 100:
            return f'오늘 가치 비교 기준: {pool_label(ev.get("출처"))} PER 중앙값 약 {per / (1 - disc / 100):.2f}배(채점 결과에서 역산)'
    return '오늘 가치 비교 기준: PER 중앙값 미확인'


def pool_label(source) -> str:
    """가치 근거 출처 문구에서 모집단 이름을 꺼낸다. 형식이 다르면 '가치 비교 모집단'."""
    text = str(source or '')
    if '+ ' in text and ' 중앙값' in text:
        return text.split('+ ', 1)[1].split(' 중앙값', 1)[0]
    return '가치 비교 모집단'

# 배점 검증 계획과 한계(2026-12-13 사용자와 합의). t-값 기준은 2 → 3 으로 고쳤다(다중검정).
VALIDATION_PLAN = [
    ('종목 수', '2026년 기준 대형주 20개(생존 편향)', 'KRX 일별매매정보로 각 시점 유가증권 전 종목(약 800개), 상장폐지 종목 포함'),
    ('기간·시점', '2023~2026년 분기(약 14시점)', '2015~2026년 매월(약 130시점), 관측 약 10만 개'),
    ('가격 자료', 'KIS 일봉(종목마다 호출)', 'KRX 하루 1회 호출로 전 종목 종가·거래대금·시가총액(한도 10,000회 안)'),
    ('실적 자료', 'DART 20개사', 'DART 약 800개사 × 분기 보고서, 하루 한도(약 2만 회, 미확인) 때문에 2~3일 수집 후 재사용'),
    ('배점 산출', '사람이 정한 값', '앞 기간(2015~2021) 항목별 IC 로 배점 계산 → 뒤 기간(2022~)에서 그대로 검증. 통과선도 같은 방식'),
    ('판단 기준', '없음', '앞 기간 IC t-값 3 이상(Harvey·Liu·Zhu 2016), 뒤 기간 같은 부호, 왕복 0.25% 비용 차감 후 시장 초과'),
]
VALIDATION_LIMITS = [
    '기준을 통과해도 "과거에 근거가 있다"는 뜻이지 앞으로의 수익을 보장하지 않는다.',
    '기준을 통과하지 못한 항목은 배점을 낮추거나 빼자는 결론이 된다.',
    '코스닥 일별매매정보는 신청하지 않아 유가증권만 대상이다. KRX 승인 만료 2027-01-09 전 갱신 필요.',
    '과거 PER·PBR 은 KRX 시가총액과 DART 순이익·자본으로 직접 계산해 가치 항목도 검증한다.',
    '손익비·금융업 대체 지표(CET1)·C 항목의 25%·50% 기준값은 이번 검증 대상이 아니다(미검증).',
]
VALIDATION_DIR = ROOT / 'logs' / 'score_weight_validation_agent'


# ---------------------------------------------------------------------------
# 순수 함수 (외부 호출 없음 — tests/test_stock_orchestrator_agent.py 에서 검사)
# ---------------------------------------------------------------------------
def judge_pick_a(results: list[dict]) -> list[dict]:
    """채점 결과에 pick-stocks A 기준을 적용한 판정 목록을 돌려준다(총점 내림차순).

    - 75점 미만: '점수 미달'.
    - 금융지주: 수요·이익·재무가 미확인(0점)이라 근거 부족 → '근거 부족(금융 지표 미확인)'.
    - 75점 이상: 하드 제외 자료를 아직 받지 못하므로 '조건부 통과'. 미확인 항목은 이유에 함께 적는다.
    - 조건부 통과가 MAX_A 를 넘으면 앞에서부터 MAX_A 개만 남기고 나머지는 '건수 초과'.
    잘못된 입력(None)은 빈 목록으로 처리한다.
    """
    rows = []
    for r in sorted(results or [], key=lambda x: (x.get('total', 0), x.get('price_bonus', 0)),
                    reverse=True):
        unknown = [e['항목'] for e in r.get('evidence') or [] if e.get('값') == '미확인']
        reasons = []
        if r.get('total', 0) < PASS_A:
            status = '점수 미달'
        elif r.get('stock') in FINANCIAL_CODES:
            status = '근거 부족(금융 지표 미확인)'
        else:
            status = '조건부 통과'
            reasons.append(HARD_EXCLUSION_UNCHECKED)
        if unknown:
            reasons.append('미확인 항목: ' + ', '.join(unknown))
        rows.append(dict(stock=r.get('stock'), name=r.get('name'), total=r.get('total', 0),
                         close=r.get('close'), price_bonus=r.get('price_bonus'),
                         status=status, reasons=reasons))
    passed = [row for row in rows if row['status'] == '조건부 통과']
    for row in passed[MAX_A:]:
        row['status'] = '건수 초과'
    passed = passed[:MAX_A]
    if passed:
        per = min(0.35, 1 / len(passed)) * MONTHLY_BUDGET   # 종목당 상한 min(35%, 100%÷n)
        for row in passed:
            row['allocation_krw'] = int(per)
    return rows


def holdings_review(holdings: list[dict], prices: dict, account_total: float,
                    usd_krw: float | None = None) -> list[dict]:
    """보유 종목별 손익률·계좌 비중·경고를 계산한다.

    - prices: 종목코드 → 종가(국내 원, 미국 달러). 없으면 '시세 미확인'.
    - 손익률은 각 통화 기준(평균단가와 같은 통화)이라 환율이 필요 없다.
    - 계좌 비중은 원화 기준. 미국 종목은 usd_krw(KIS t_rate)가 있어야 계산하고, 없으면 '환율 미확인'.
    - 비중이 CONCENTRATION_WARN 을 넘으면 경고, 은행지주 2종목은 합산 비중을 단다.
    Raises:
        ValueError: account_total 이 0 이하(잘못된 입력).
    """
    if not account_total or account_total <= 0:
        raise ValueError('account_total 은 양수여야 합니다')
    out = []
    for h in holdings or []:
        price = prices.get(h['code'])
        row = dict(account=h.get('account'), market=h.get('market'), code=h['code'],
                   name=h.get('name'), qty=h.get('qty'), avg_price=h.get('avg_price'),
                   price=price, pnl_pct=None, weight_pct=None, flags=[])
        if not (price and h.get('avg_price')):
            row['flags'].append('시세 미확인')
            out.append(row)
            continue
        row['pnl_pct'] = round((price / h['avg_price'] - 1) * 100, 2)
        fx = 1.0 if h.get('market') == 'KR' else usd_krw
        if fx:
            row['weight_pct'] = round(price * fx * h['qty'] / account_total * 100, 1)
            if row['weight_pct'] > CONCENTRATION_WARN:
                row['flags'].append(f'단일 종목 비중 {CONCENTRATION_WARN:.0f}% 초과')
        else:
            row['flags'].append('환율 미확인(원화 비중 미계산)')
        out.append(row)
    banks = [r for r in out if r['code'] in ('086790', '139130') and r['weight_pct'] is not None]
    if len(banks) >= 2:
        total = round(sum(r['weight_pct'] for r in banks), 1)
        for r in banks:
            r['flags'].append(f'은행지주 2종목 합산 비중 {total}%')
    return out


def _sma(values: list[float], n: int) -> float | None:
    """마지막 n개 평균. 부족하면 None."""
    return sum(values[-n:]) / n if len(values) >= n else None


def judge_holding(row: dict, bars: list[dict] | None, note: str | None = None) -> dict:
    """보유 종목 1건에 가격 추세 규칙 판정을 붙인다(원래 투자 논리는 자동 평가하지 않는다).

    - 일봉 60개 미만이면 '판정 보류(일봉 부족)'.
    - 종가 < 50일선 이고 50일선이 10거래일 전보다 낮으면(하락하는 50일선) '정리 검토'.
    - 그 외 종가 < 20일선 이면 '축소 검토'.
    - 그 외 '보유'.
    - 수익 50% 이상이면 스킬 3-1 점검 문구를 덧붙인다. 손실 자체는 판정 근거로 쓰지 않는다.
    - note(조치 조건 확인 결과)가 있으면 reasons 끝에 붙인다.
    """
    out = dict(row)
    closes = [b['close'] for b in (bars or [])]
    reasons: list[str] = []
    if len(closes) < 60:
        verdict = '판정 보류(일봉 부족)'
    else:
        close, ma20, ma50 = closes[-1], _sma(closes, 20), _sma(closes, 50)
        ma50_prev = _sma(closes[:-10], 50)
        if close < ma50 and ma50 < ma50_prev:
            verdict, reasons = '정리 검토', ['종가가 하락하는 50일선 아래']
        elif close < ma20:
            verdict, reasons = '축소 검토', ['종가 20일선 이탈']
        else:
            verdict, reasons = '보유', ['20일선 위·추세 유지']
        # 메일 근거용: 판정에 쓴 값 그대로 남긴다.
        out['ma'] = dict(close=close, ma20=round(ma20, 2), ma50=round(ma50, 2), ma50_10d_ago=round(ma50_prev, 2))
    if (out.get('pnl_pct') or 0) >= 50:
        reasons.append('수익 50% 이상: 일부 이익 실현·안전선 상향 점검(스킬 3-1)')
    if note:
        reasons.append(note)
    out.update(verdict=verdict, reasons=reasons)
    return out


def im_condition_note(trend: dict | None) -> str:
    """iM금융지주 조치 조건 문구. trend = korea_daily_report_agent.fetch_net_income_trend 결과.

    사용자 조건: 다음 분기에도 순이익 감소가 이어지면 비중 축소 검토.
    - 최근 보고서 2건의 누적 순이익 전년 대비가 모두 음수 → '감소 지속 — 비중 축소 검토 조건 충족'
    - 최근 1건만 음수 → '최근 감소 — 다음 보고서 확인'
    - 최근이 0 이상 → '감소 아님'
    """
    trend = trend or {}
    reports = trend.get('reports') or []
    if not reports:
        return f"조치 조건(순이익 감소 지속) 미확인 — {trend.get('error') or '자료 없음'}"
    parts = [f"{r['period']} 누적 순이익 {r['this'] / 1e8:,.0f}억원(전년 대비 {r['yoy_pct']:+.2f}%)"
             for r in reports[:2]]
    if len(reports) >= 2 and reports[0]['yoy_pct'] < 0 and reports[1]['yoy_pct'] < 0:
        state = '감소 지속 — 비중 축소 검토 조건 충족'
    elif reports[0]['yoy_pct'] < 0:
        state = '최근 감소 — 다음 보고서 확인'
    else:
        state = '감소 아님'
    return f"{'; '.join(parts)} → {state} (DART)"


def kim_condition_note(reit: dict | None) -> str:
    """킴코 리얼티 조치 조건 문구. reit = global_stock_agent.fetch_reit_ffo_occupancy 결과.

    사용자 조건: 다음 실적에서 임대율과 주당 FFO 가 함께 하락하는지.
    - 최근 보도자료 2건(직전 분기 대비)에서 FFO·임대율이 모두 내려가면 '동반 하락 — 조건 충족'.
    - 2건이 없거나 임대율을 못 읽으면 '직전 분기 비교 미확인'.
    """
    reit = reit or {}
    releases = reit.get('releases') or []
    if not releases:
        return f"조치 조건(임대율·주당 FFO 동반 하락) 미확인 — {reit.get('error') or '보도자료 미확보'}"
    cur = releases[0]
    occ = f"{cur['occupancy']}%" if cur.get('occupancy') is not None else '미확인'
    prev_year = f"(전년 동기 ${cur['ffo_prev']:.2f})" if cur.get('ffo_prev') is not None else ''
    text = f"{cur.get('filing_date', '?')} 실적 주당 FFO ${cur['ffo']:.2f}{prev_year}, 임대율 {occ}"
    if len(releases) < 2 or cur.get('occupancy') is None or releases[1].get('occupancy') is None:
        return f"{text} → 직전 분기 비교 미확인 (SEC)"
    prev = releases[1]
    both_down = cur['ffo'] < prev['ffo'] and cur['occupancy'] < prev['occupancy']
    state = '동반 하락 — 조건 충족' if both_down else '동반 하락 아님'
    return f"{text} (직전 분기 ${prev['ffo']:.2f}·{prev['occupancy']}%) → {state} (SEC)"


def condition_notes(results: list[dict], extra: dict | None = None) -> dict:
    """사용자 보유 의견의 조치 조건을 확인 가능한 범위에서 문구로 만든다(종목코드 → 문구).

    - LG유플러스(032640): 채점 결과 '수요'(DART 매출 증가율) 값으로 매출 회복 여부를 본다.
    - iM금융지주(139130): extra['139130'] = fetch_net_income_trend 결과 → im_condition_note.
    - 킴코 리얼티(KIM)  : extra['KIM'] = fetch_reit_ffo_occupancy 결과 → kim_condition_note.
    extra 가 없으면(조회 안 함·실패) 두 종목은 '미확인'으로 표시한다.
    """
    extra = extra or {}
    notes = {IM_STOCK_CODE: im_condition_note(extra.get(IM_STOCK_CODE)),
             'KIM': kim_condition_note(extra.get('KIM'))}
    for r in results or []:
        if r.get('stock') != '032640':
            continue
        demand = next((e.get('값') for e in r.get('evidence') or [] if e.get('항목') == '수요'), None)
        if isinstance(demand, (int, float)):
            state = '회복 확인' if demand >= 0 else '회복 미확인 — 추가 매수 보류 유지'
            notes['032640'] = f'매출 증가율 {demand:+.2f}% ({state})'
        else:
            notes['032640'] = '매출 증가율 미확인'
    return notes


def should_backtest(today: date, last_week: str | None) -> bool:
    """오늘이 BACKTEST_WEEKDAY 이고 이번 ISO 주에 아직 돌지 않았으면 True."""
    week = '{0}-W{1:02d}'.format(*today.isocalendar()[:2])
    return today.weekday() == BACKTEST_WEEKDAY and last_week != week


def build_report(asof: str, picks: list[dict], holdings: list[dict], backtest: dict | None,
                 krx_summary: dict) -> str:
    """텔레그램 1건(CHUNK_LIMIT 이하)에 맞는 보고서 본문을 만든다."""
    passed = [p for p in picks if p['status'] == '조건부 통과']
    lines = [f'주식 오케스트레이터 | {asof} KST',
             f'A 기준(75점) 조건부 통과 {len(passed)}/{MAX_A}', '']
    if passed:
        lines.append('[A 조건부 통과 — 하드 제외 미확인]')
        for i, p in enumerate(passed, 1):
            lines.append(f"{i}. {p['name']}({p['stock']}) {p['total']}점 · "
                         f"{int(p['close'] or 0):,}원 · 월 배분 상한 {p.get('allocation_krw', 0):,}원")
    else:
        lines.append('[A 통과 없음 — 현금 보유]')
    watch = [p for p in picks if p['status'] != '조건부 통과'][:3]
    if watch:
        lines.append('[관찰 후보]')
        for p in watch:
            lines.append(f"- {p['name']} {p['total']}점 · {p['status']}")
    lines.append('')
    lines.append('[보유 종목 점검]')
    for h in holdings:
        pnl = f"{h['pnl_pct']:+.2f}%" if h['pnl_pct'] is not None else '미확인'
        weight = f"{h['weight_pct']}%" if h['weight_pct'] is not None else '미확인'
        verdict = h.get('verdict', '판정 없음')
        why = f"({', '.join(h.get('reasons') or [])})" if h.get('reasons') else ''
        flag = f" · {'; '.join(h['flags'])}" if h['flags'] else ''
        lines.append(f"- {h['name']} {verdict}{why} · 손익 {pnl} · 비중 {weight}{flag}")
    lines.append('')
    lines.append('[KRX 종가 대조] ' + (' · '.join(f'{k} {v}' for k, v in krx_summary.items())
                                     if krx_summary else '대상 없음'))
    if backtest:
        ic = (backtest.get('item_ic') or {}).get('total', {})
        lines.append(f"[주간 백테스트] 관측 {backtest.get('observations', 0)}건 · "
                     f"총점 IC {ic.get('mean_ic', '미확인')} · 결과 {backtest.get('saved', '미확인')}")
    lines.append('')
    lines.append('※ 하드 제외 자료 미확보 → 75점 이상도 조건부 통과(확정 선정 아님).')
    lines.append('※ 보유 판정은 20·50일선 규칙 판정이며 원래 투자 논리 평가가 아닙니다. '
                 '환율은 KIS 해외 현재가상세 t_rate. 월 투자금 100만원은 기본값(실제 금액 미확인).')
    lines.append('※ 리서치이며 수익 보장·매매 권유·투자자문이 아닙니다. 주문 기능 없음.')
    return '\n'.join(lines)


def pick_learning_topic(day: date) -> tuple[str, str, str]:
    """날짜로 '오늘의 주식 공부' 주제 1개를 고른다(하루 1개씩 순서대로 돈다)."""
    return LEARNING_TOPICS[day.toordinal() % len(LEARNING_TOPICS)]


# 공부 참고 링크에서 뺄 SNS·동영상 도메인(2026-12-13 사용자 요청: "공부 링크 품질 필터(SNS 제외)").
SNS_DOMAINS = ('x.com', 'twitter.com', 'facebook.com', 'instagram.com', 'threads.net', 'tiktok.com',
               'youtube.com', 'youtu.be', 'band.us', 'linkedin.com')


def is_sns(url: str) -> bool:
    """URL 호스트가 SNS_DOMAINS(하위 도메인 포함)면 True."""
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or '').lower()
    return any(host == d or host.endswith('.' + d) for d in SNS_DOMAINS)


def clean_snippet(text: str, limit: int = 160) -> str:
    """검색 요약의 마크다운 잔재(#, -, *, > 머리표)와 줄바꿈을 지우고 limit 자로 자른다."""
    import re
    lines = [re.sub(r'^[\s#>*\-]+', '', line).strip() for line in (text or '').splitlines()]
    return re.sub(r'\s+', ' ', ' '.join(x for x in lines if x)).strip()[:limit]


def fetch_learning_links(term: str, search_fn=None) -> dict:
    """common_function.web_search 로 주제 참고 링크를 찾아 SNS 를 빼고 최대 3개를 돌려준다.

    검색은 6개를 받아 SNS 를 거른 뒤 앞에서 3개만 쓴다. 제목은 80자, 요약은 clean_snippet 160자.
    실패하면 links=[]·error 에 이유(키 노출 방지를 위해 예외 종류만).
    """
    from common.common_function import web_search
    try:
        found = web_search(f'{term} 뜻 주식 초보 설명', max_results=6, search_fn=search_fn)
    except Exception as exc:  # WebSearchUnavailable·네트워크 오류 — 종류만 남긴다(키 노출 방지)
        return {'links': [], 'error': f'웹 검색 불가: {type(exc).__name__}'}
    links = [dict(title=(x.get('title') or x['url'])[:80], url=x['url'], content=clean_snippet(x.get('content')))
             for x in found if not is_sns(x['url'])][:3]
    return {'links': links, 'error': None if links else '검색 결과 없음(SNS 제외 후)'}


def _price(value, market: str | None) -> str:
    """국내는 원 단위 정수, 미국은 달러 소수 2자리로 표시한다. 없으면 '미확인'."""
    if value is None:
        return '미확인'
    return f'{value:,.0f}원' if market == 'KR' else f'${value:,.2f}'


def action_condition(h: dict) -> str:
    """보유 종목 1건의 다음 조치 조건(무엇이 보이면 판정이 바뀌는지)을 숫자와 함께 만든다."""
    ma, market = h.get('ma') or {}, h.get('market')
    verdict = h.get('verdict', '')
    if not ma:
        text = '일봉 60개가 모이면 판정(지금은 판정 보류).'
    elif verdict == '정리 검토':
        text = (f"종가가 50일선 {_price(ma['ma50'], market)} 위로 다시 올라서면 보유로 복귀. "
                '그 전까지 신규·추가 매수 없음, 비중 축소 또는 정리 여부를 직접 판단.')
    elif verdict == '축소 검토':
        text = (f"종가가 20일선 {_price(ma['ma20'], market)} 위로 회복하면 보유 복귀. "
                f"하락하는 50일선 {_price(ma['ma50'], market)} 아래로 마감하면 정리 검토로 격상.")
    else:
        text = f"종가가 20일선 {_price(ma['ma20'], market)} 아래로 마감하면 축소 검토."
    if (h.get('pnl_pct') or 0) >= 50:
        text += ' 수익 구간이므로 안전선(추적 손절)을 매수가 이상으로 올리고 일부 이익 실현을 검토.'
    return text


def latest_validation(folder: Path = VALIDATION_DIR) -> dict | None:
    """score_weight_validation_agent 의 가장 최근 result_*.json 을 읽는다. 없거나 깨졌으면 None."""
    files = sorted(folder.glob('result_*.json')) if folder.exists() else []
    if not files:
        return None
    try:
        return dict(json.loads(files[-1].read_text(encoding='utf-8')), file=files[-1].name)
    except ValueError:
        return None


def validation_status(key: str | None, group: str, validation: dict | None) -> str:
    """항목 1개의 검증 상태 문구. 결과가 없으면 '검증 전', 키가 없으면 '이번 검증 대상 아님'."""
    if key is None:
        return '미검증(이번 검증 대상 아님)'
    if not validation or not validation.get('train'):
        return '검증 전 — 과거 자료 수집 대기(score_weight_validation_agent)'
    stats = validation['train'].get(key) or {}
    weights = (validation.get('weights') or {}).get('B' if group.startswith('B') else 'A') or {}
    w = weights.get(key) or {}
    return (f"앞 기간 IC {stats.get('mean')} · t {stats.get('t')} → {w.get('status', '배점 없음')} "
            f"{w.get('weight', 0)}점 (결과 {validation.get('file')})")


def evidence_section_html(validation: dict | None = None, results: list[dict] | None = None) -> str:
    """메일 마지막 '항목별 근거'(A·B·C, 비교 기준·계산 방법·한계 포함) + 배점 검증 계획·한계 HTML."""
    e = lambda v: html.escape(str(v))  # noqa: E731
    table = '<table border="1" cellpadding="4" cellspacing="0" style="border-collapse:collapse;font-size:12px">'
    out = ['<h3>항목별 근거</h3><p style="font-size:12px">근거는 항목의 "방향"을 뒷받침하는 연구·자료입니다. '
           '배점 숫자와 통과선은 사람이 정한 값이며 아래 검증 계획으로 확인 중입니다.</p>']
    for group, rows in ITEM_EVIDENCE.items():
        out.append(f'<h4>{e(group)}</h4>' + table + '<tr><th>항목</th><th>배점·기준</th><th>무엇을 보나</th>'
                   '<th>비교 기준·계산 방법·한계</th><th>근거</th><th>출처</th><th>검증 상태</th></tr>')
        for name, weight, what, why, sources, key in rows:
            links = '<br>'.join(f'<a href="{e(u)}">{e(t)}</a>' for t, u in sources) or '실무 원칙(학술 출처 없음)'
            out.append(f'<tr><td>{e(name)}</td><td>{e(weight)}</td><td>{e(what)}</td>'
                       f'<td>{e(ITEM_BASIS.get(name, "미확인"))}</td><td>{e(why)}</td>'
                       f'<td>{links}</td><td>{e(validation_status(key, group, validation))}</td></tr>')
        out.append('</table>')
        if group.startswith('A'):
            out.append(f'<p style="font-size:12px">{e(value_pool_note(results or []))}. 하드 제외(계속기업·감사의견·'
                       'FCF 3년·차환위험)는 자료 미확보로 적용하지 않음.</p>')
    out.append('<h4>배점 근거 검증 계획</h4>' + table + '<tr><th>항목</th><th>지금</th><th>바꾸면</th></tr>'
               + ''.join(f'<tr><td>{e(a)}</td><td>{e(b)}</td><td>{e(c)}</td></tr>' for a, b, c in VALIDATION_PLAN)
               + '</table><p style="font-size:12px">t-값 3 기준: <a href="https://nber.org/papers/w20592">'
               'Harvey·Liu·Zhu (2016) ...and the Cross-Section of Expected Returns</a></p>'
               '<h4>미리 알려 드리는 한계</h4><ul>' + ''.join(f'<li>{e(x)}</li>' for x in VALIDATION_LIMITS) + '</ul>')
    return '\n'.join(out)


def value_pool_median(results: list[dict]) -> float | None:
    """가치 비교 모집단(KRX 시총 상위 200, 실패 시 KODEX200 상위 30) PER 중앙값을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). B 밸류 점수에 넘긴다."""
    for r in results or []:
        disc = next((ev.get('값') for ev in r.get('evidence') or [] if ev.get('항목') == '가치'), None)
        if r.get('stock') not in FINANCIAL_CODES and isinstance(disc, (int, float)) and r.get('per') and disc < 100:
            return round(r['per'] / (1 - disc / 100), 2)
    return None


def run_small_budget(results: list[dict]) -> dict:
    """B(소액 선별)를 small_budget_agent.main() 으로 계산한다. 기준일은 채점 결과의 KIS 종가일. 실패해도 메일은 만든다."""
    try:
        from stock_agent import small_budget_agent
        day = max((r.get('price_date') or '' for r in results or []), default='').replace('-', '') or None
        return small_budget_agent.main(day, value_pool_median(results))
    except Exception as exc:  # 조회 실패는 이유만 남긴다(지어내지 않는다)
        return dict(status=f'B 계산 실패: {type(exc).__name__}', picks=[], watch=[])


def small_section_html(small: dict | None, holdings: list[dict]) -> str:
    """메일 'B. 소액 선별' 섹션. 통과 종목은 차수별 수량·금액, 관찰 후보는 점수·탈락 이유를 싣는다."""
    e = lambda v: html.escape(str(v))  # noqa: E731
    small = small or {}
    held = {h.get('code') for h in holdings or []}
    picks, watch = small.get('picks') or [], small.get('watch') or []
    rules = small.get('rules') or {}
    out = [f"<h3>B. 소액 선별 (8개 항목 · 75점 · 총 50만원 · 종목당 상한 {rules.get('cap_per_stock', 166666):,}원)</h3>"
           f"<p>요청 건수: 3 / 통과 건수: {len(picks)} · 기준일 {e(small.get('day', '미확인'))} · 후보 {e(small.get('candidates', 0))}개 "
           f"· 상태 {e(small.get('status', '미확인'))}</p>"]
    table = ('<table border="1" cellpadding="4" cellspacing="0" style="border-collapse:collapse;font-size:13px">'
             '<tr><th>구분</th><th>종목</th><th>총점(추세/진입/손익비/이익/재무/밸류/적합/변동)</th><th>현재가</th>'
             '<th>핵심 근거</th><th>탈락·위험</th><th>무효화가·목표</th><th>차수별 수량·금액</th></tr>')
    rows = [('통과', s) for s in picks] + [('관찰', s) for s in watch]
    if not picks:
        out.append('<p><b>선정 없음 — 현금 보유</b></p>')
    if rows:
        out.append(table)
        for kind, s in rows:
            m, p, it = s.get('metrics') or {}, s.get('plan') or {}, s.get('items') or {}
            pts = '/'.join(str(it.get(k, 0)) for k in ('trend', 'entry', 'rr', 'profit', 'finance', 'value', 'fit', 'vol'))
            why = (f"63일 상대강도 {m.get('rs_pct')}%p · 20일선 {m.get('ma20')} · 50일선 {m.get('ma50')} · "
                   f"{'신고가 돌파' if m.get('breakout') else '눌림목' if m.get('pullback') else '진입 신호 없음'} · 손익비 {m.get('rr')}")
            plan = (f"1차 {p['first_qty']}주 {p['first_amount']:,}원 / 목표 {p['target_qty']}주 {p['max_amount']:,}원"
                    if p else '-')
            dup = ' · 보유 중복' if s.get('code') in held else ''
            out.append(f"<tr><td>{kind}</td><td>{e(s.get('name'))}({e(s.get('code'))}){dup}</td><td>{s.get('total')} ({pts})</td>"
                       f"<td>{s.get('close', 0):,.0f}원</td><td>{e(why)}</td><td>{e('; '.join(s.get('hard') or []) or '-')}</td>"
                       f"<td>{e(p.get('stop', '-'))} / {e(p.get('target', '-'))}</td><td>{e(plan)}</td></tr>")
        out.append('</table>')
    out.append('<p style="font-size:12px">무효화가 = 진입가 − 2×ATR(20일), 종가 확인 후 정리. 목표 = 종가 + 20일 박스 높이(실무 규칙). '
               '추가 매수는 수익 중일 때만(물타기 금지). 대상: KRX 유가증권 5천~1만6천원·시총 1,000억원↑·거래대금 10억원↑(코스닥·미국 미포함). '
               '소수점 매매·수수료·세금 미확인.</p>')
    return '\n'.join(out)


def build_email_html(asof: str, results: list[dict], picks: list[dict], holdings: list[dict],
                     krx_summary: dict, learning: dict, backtest: dict | None = None,
                     validation: dict | None = None, small: dict | None = None) -> str:
    """메일용 상세 보고서(HTML). 순서: 요약 → A 선별 → 보유 점검(조치 조건) → 오늘의 주식 공부
    → 근거(원자료·판정 규칙·KRX 대조) → 항목별 근거(A·B·C) → 출처(맨 아래).

    텔레그램 본문(build_report)보다 자세하다: 항목별 점수, 판정에 쓴 종가·이동평균값, 숫자가 들어간 조치 조건,
    DART·SEC 조건 확인 결과, 7항목 원자료와 출처를 싣는다. 모든 문자열은 html.escape 로 감싼다.
    """
    e = lambda v: html.escape(str(v))  # noqa: E731 - 짧은 이스케이프 도우미
    td = lambda *cells: '<tr>' + ''.join(f'<td>{c}</td>' for c in cells) + '</tr>'  # noqa: E731
    th = lambda *cells: '<tr>' + ''.join(f'<th>{e(c)}</th>' for c in cells) + '</tr>'  # noqa: E731
    table = '<table border="1" cellpadding="4" cellspacing="0" style="border-collapse:collapse;font-size:13px">'
    passed = [p for p in picks if p['status'] == '조건부 통과']
    by_code = {r.get('stock'): r for r in results or []}
    out = [f'<h2>주식 오케스트레이터 상세 보고서</h2><p>실행 {e(asof)} KST · 리서치 자료(매매 권유 아님)</p>']

    # 1) 요약
    warn = [h for h in holdings if h.get('flags')]
    out.append('<h3>요약</h3><ul>'
               f'<li>A 기준(75점) 조건부 통과 <b>{len(passed)}/{MAX_A}</b>'
               f"{' — 현금 보유' if not passed else ''}</li>"
               f"<li>보유 {len(holdings)}종목: " + ', '.join(
                   f"{e(v)} {sum(1 for h in holdings if h.get('verdict') == v)}"
                   for v in ('보유', '축소 검토', '정리 검토')) + '</li>'
               f"<li>경고: {e('; '.join(sorted({f for h in warn for f in h['flags']})) or '없음')}</li></ul>")

    # 2) A 선별 (항목별 점수까지)
    out.append(f'<h3>A. 종목 선별 (75점 · 최대 {MAX_A}종목)</h3>' + table
               + th('순위', '종목', '총점', '상태', '종가', '항목 점수(수요/이익/가치/재무/환원/상대/시점)', '월 배분 상한'))
    for i, p in enumerate(picks[:8], 1):
        scores = (by_code.get(p['stock']) or {}).get('scores') or []
        out.append(td(i, f"{e(p['name'])}({e(p['stock'])})", p['total'], e(p['status']),
                      _price(p.get('close'), 'KR'), e('/'.join(str(s) for s in scores) or '미확인'),
                      f"{p['allocation_krw']:,}원" if p.get('allocation_krw') else '-'))
    out.append('</table><p style="font-size:12px">하드 제외(계속기업·감사의견·FCF 3년·차환위험) 자료 미확보 → '
               '75점 이상도 조건부 통과입니다. 월 투자금 100만원은 기본값(실제 금액 미확인).</p>')

    # 3) 보유 점검 + 조치 조건
    out.append('<h3>C. 보유 종목 점검과 조치 조건</h3>' + table
               + th('종목', '판정', '손익', '비중', '종가 / 20일선 / 50일선', '다음 조치 조건', '조건 확인·경고'))
    for h in holdings:
        ma, market = h.get('ma') or {}, h.get('market')
        line = (' / '.join(_price(ma.get(k), market) for k in ('close', 'ma20', 'ma50')) if ma else '미확인')
        pnl = f"{h['pnl_pct']:+.2f}%" if h.get('pnl_pct') is not None else '미확인'
        weight = f"{h['weight_pct']}%" if h.get('weight_pct') is not None else '미확인'
        reasons = list(h.get('reasons') or [])
        checks = (reasons[1:] if ma else reasons) + list(h.get('flags') or [])  # 첫 줄(추세 이유)은 판정 칸과 중복
        out.append(td(e(h['name']), f"<b>{e(h.get('verdict', '판정 없음'))}</b>", pnl, weight, line,
                      e(action_condition(h)), '<br>'.join(e(c) for c in checks) or '-'))
    out.append('</table>')
    if small is not None:
        out.append(small_section_html(small, holdings))      # B 는 보유 점검 다음, 공부 앞

    # 4) 오늘의 주식 공부
    term, definition, used = learning.get('topic') or ('미확인', '', '')
    out.append(f'<h3>오늘의 주식 공부 — {e(term)}</h3><p>{e(definition)}</p>'
               f'<p>이 보고서에서 쓰는 곳: {e(used)}</p>')
    if learning.get('links'):
        out.append('<ul>' + ''.join(
            f"<li><a href=\"{e(x['url'])}\">{e(x['title'] or x['url'])}</a> — {e(x['content'][:160])}</li>"
            for x in learning['links']) + '</ul>')
    else:
        out.append(f"<p>참고 링크: {e(learning.get('error') or '없음')}</p>")

    # 5) 근거 (맨 아래)
    out.append('<hr><h3>근거</h3><h4>A 상위 종목 7항목 원자료</h4>')
    for r in sorted(results or [], key=lambda x: x.get('total', 0), reverse=True)[:EVIDENCE_TOP]:
        out.append(f"<p><b>{e(r.get('name'))}({e(r.get('stock'))})</b> 총점 {r.get('total')} · "
                   f"PER {e(r.get('per'))} · PBR {e(r.get('pbr'))} · 종가일 {e(r.get('price_date'))}</p>"
                   + table + th('항목', '지표', '값', '점수/만점', '출처'))
        for ev in r.get('evidence') or []:
            out.append(td(e(ev.get('항목')), e(ev.get('지표')), e(ev.get('값')),
                          f"{ev.get('점수')}/{ev.get('만점')}", e(ev.get('출처'))))
        out.append('</table>')
    out.append('<h4>판정 규칙</h4><ul>'
               '<li>A 선별: 7항목 합계 100점, 75점 이상 조건부 통과, 종목당 월 배분 상한 min(35%, 100%÷통과 수).</li>'
               '<li>보유 판정: 종가가 하락하는 50일선(10거래일 전보다 낮음) 아래 → 정리 검토, '
               '종가가 20일선 아래 → 축소 검토, 그 외 보유. 손실만으로 정리를 권하지 않는다.</li>'
               f'<li>경고: 단일 종목 비중 {CONCENTRATION_WARN:.0f}% 초과, 은행지주 2종목 합산 비중.</li>'
               '<li>iM금융지주: DART 연결 당기순이익 누계가 최근 보고서 2건 모두 전년보다 줄면 감소 지속.</li>'
               '<li>킴코 리얼티: 최근 실적 보도자료 2건(직전 분기 대비) 주당 FFO·임대율이 함께 하락하면 조건 충족.</li></ul>')
    out.append('<h4>KRX 종가 대조</h4><p>' + (e(' · '.join(f'{k} {v}' for k, v in krx_summary.items()))
                                             if krx_summary else '대상 없음') + '</p>')
    if backtest:
        ic = (backtest.get('item_ic') or {}).get('total', {})
        out.append(f"<h4>주간 백테스트</h4><p>관측 {e(backtest.get('observations', 0))}건 · "
                   f"총점 IC {e(ic.get('mean_ic', '미확인'))}</p>")
    out.append(evidence_section_html(validation, results))
    out.append('<h4>출처</h4><ul>'
               '<li>KIS Open API 일봉·현재가·해외 일봉·환율(t_rate), DART 3분기보고서·배당, KRX 일별매매정보 — '
               'stock_agent/stock_orchestrator_agent.py 실행 결과</li>'
               '<li>iM금융지주 순이익: DART fnlttSinglAcnt.json(연결 당기순이익 누계)</li>'
               '<li>킴코 리얼티 FFO·임대율: <a href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&amp;CIK=0000879101'
               '&amp;type=8-K">SEC EDGAR 8-K Ex.99.1</a></li></ul>'
               '<p style="font-size:12px">리서치이며 수익 보장·매매 권유·투자자문이 아닙니다. 주문 기능 없음. '
               '소수점 매매·수수료·세금·계좌 조건은 미확인.</p>')
    return '\n'.join(out)


# ---------------------------------------------------------------------------
# LangGraph 에이전트
# ---------------------------------------------------------------------------
class AgentState(TypedDict, total=False):
    started_at: str      # 실행 시작 시각(ISO, KST)
    run_date: str        # 실행일 YYYY-MM-DD (발송 중복 방지 키)
    keys_ok: bool        # KIS·DART 키가 모두 있는지(KRX 는 없어도 진행, 대조만 '키 미설정')
    results: list        # score_korea20_agent.main() 결과
    picks: list          # judge_pick_a 결과
    holdings: list       # holdings_review 결과
    backtest: dict       # 주 1회 백테스트 요약(없으면 비움)
    report: str          # 보고서 본문
    usd_krw: float       # KIS 해외 현재가상세 t_rate(당일환율). 못 받으면 None
    krx_summary: dict    # KRX 종가 대조 상태별 개수
    saved: dict          # save_triple 결과(문서 ID·링크 3키)
    sent: dict           # 발송 결과(message_id 목록 또는 건너뛴 이유)
    learning: dict       # 오늘의 주식 공부(topic, links, error)
    email_path: str      # 메일용 상세 HTML 파일 경로(프로젝트 기준)
    small: dict          # B(소액 선별) 결과 — small_budget_agent.main() 반환값, MongoDB small_budget 필드로 저장


# 인증키 존재 여부만 확인한다. 키 값은 출력하지 않는다.
def keys_node(state: AgentState) -> dict:
    """KIS·DART·KRX 키 존재 여부를 출력하고 keys_ok 를 정한다."""
    keys = {n: bool(os.getenv(n)) for n in scorer.KEY_NAMES}
    krx = bool(os.getenv(krx_openapi_probe.KEY_NAME))
    print(json.dumps(dict(keys=keys, krx_key=krx, save_to_db=SAVE_TO_DB,
                          send_telegram=SEND_TELEGRAM), ensure_ascii=False))
    return {'keys_ok': all(keys.values())}


def route_after_keys(state: AgentState) -> str:
    """분기: 키가 없으면 'missing', 있으면 'run'."""
    return 'run' if state.get('keys_ok') else 'missing'


def missing_node(state: AgentState) -> dict:
    """키 미설정이면 조회하지 않고 이유만 보고서로 남긴다."""
    return {'report': 'KIS·DART 인증키 미설정 — 조회하지 않음'}


# 한국 20종목 채점(원본 에이전트 그대로 호출).
def score_node(state: AgentState) -> dict:
    """score_korea20_agent.main() 을 호출한다. 0건이면 뒤 단계가 의미 없으므로 멈춘다."""
    results = scorer.main()
    if not results:
        raise RuntimeError('채점 결과 0건')
    return {'results': results}


# A 기준 판정(75점·최대 5건·하드 제외 확인 상태).
def judge_node(state: AgentState) -> dict:
    """judge_pick_a 로 판정한다. 외부 조회가 없다."""
    return {'picks': judge_pick_a(state['results'])}


def fetch_us_bars(client, symbol: str, excd: str, n: int = 70) -> list[dict]:
    """KIS 해외 일봉(kis_routes 'US', 수정주가 MODP=1)을 최근 완료 n개까지 모은다."""
    route, tr_id = scorer.SETTINGS['kis_routes']['US']
    end = datetime.now(KST).date() - timedelta(days=1)          # 장중 봉 제외
    rows: list[dict] = []
    for _ in range(4):
        params = dict(AUTH='', EXCD=excd, SYMB=symbol, GUBN='0', BYMD=end.strftime('%Y%m%d'), MODP='1')
        page = [r for r in scorer.kis_get(client, route, params, tr_id).get('output2', [])
                if r and r.get('xymd')]
        if not page:
            break
        rows.extend(page)
        parsed = scorer.parse_bars(rows, 'US')
        if len(parsed) >= n:
            return parsed[-n:]
        new_end = date.fromisoformat(parsed[0]['date']) - timedelta(days=1)
        if new_end >= end:
            break
        end = new_end
    return scorer.parse_bars(rows, 'US')


def fetch_usd_krw(client, symbol: str, excd: str) -> float | None:
    """KIS 해외주식 현재가상세(kis_routes 'US_PRICE_DETAIL')의 t_rate(당일환율). 숫자가 아니면 None."""
    route, tr_id = scorer.SETTINGS['kis_routes']['US_PRICE_DETAIL']
    output = scorer.kis_get(client, route, dict(AUTH='', EXCD=excd, SYMB=symbol), tr_id).get('output') or {}
    rate = scorer.number(output.get('t_rate'))
    return rate if rate and rate > 0 else None


# 보유 종목 점검: 국내·미국 일봉과 환율을 받아 손익·비중·규칙 판정·조치 조건을 만든다.
def holdings_node(state: AgentState) -> dict:
    """holdings.json 을 읽어 시세·환율을 모으고 holdings_review → judge_holding 으로 점검한다.

    종목 하나·환율 조회가 실패해도 나머지는 계속한다. 실패 값은 '미확인'으로 남긴다(지어내지 않는다).
    """
    data = json.loads(HOLDINGS_FILE.read_text(encoding='utf-8'))
    client, prices, bars_map, usd_krw = scorer._client(), {}, {}, None
    for h in data['holdings']:
        try:
            if h['market'] == 'KR':
                bars = scorer.fetch_bars(client, h['code'])
            else:
                bars = fetch_us_bars(client, h['code'], h.get('excd', 'NYS'))
                if usd_krw is None:
                    usd_krw = fetch_usd_krw(client, h['code'], h.get('excd', 'NYS'))
        except Exception:  # 실패하면 '시세 미확인'·'환율 미확인'으로 남긴다
            bars = []
        bars_map[h['code']] = bars
        if bars:
            prices[h['code']] = bars[-1]['close']
    rows = holdings_review(data['holdings'], prices, data['account_total_krw'], usd_krw)
    # 조치 조건 자료는 도메인 에이전트 함수로 조회한다. 실패해도 점검은 계속하고 '미확인'으로 남긴다.
    extra: dict = {}
    try:
        from stock_agent import korea_daily_report_agent as korea_report
        extra[IM_STOCK_CODE] = korea_report.fetch_net_income_trend(IM_STOCK_CODE)
    except Exception as exc:
        extra[IM_STOCK_CODE] = {'reports': [], 'error': f'조회 실패: {type(exc).__name__}'}
    try:
        from stock_agent import global_stock_agent
        extra['KIM'] = global_stock_agent.fetch_reit_ffo_occupancy(KIM_CIK)
    except Exception as exc:
        extra['KIM'] = {'releases': [], 'error': f'조회 실패: {type(exc).__name__}'}
    notes = condition_notes(state['results'], extra)
    judged = [judge_holding(r, bars_map.get(r['code']), notes.get(r['code'])) for r in rows]
    print(json.dumps(dict(usd_krw=usd_krw, usd_krw_source='KIS HHDFS76200200 t_rate',
                          priced=sum(r['price'] is not None for r in rows)), ensure_ascii=False))
    return {'holdings': judged, 'usd_krw': usd_krw}


def route_after_holdings(state: AgentState) -> str:
    """분기: 주 1회 백테스트 요일이면 'backtest', 아니면 'report'."""
    marker = STATE_DIR / 'backtest_week.txt'
    last = marker.read_text(encoding='utf-8').strip() if marker.exists() else None
    today = date.fromisoformat(state['run_date'])
    return 'backtest' if should_backtest(today, last) else 'report'


# 주 1회 채점표 백테스트(원본 에이전트 그대로 호출).
def backtest_node(state: AgentState) -> dict:
    """score_backtest_korea20_agent.main() 을 호출하고 이번 주 실행 표식을 남긴다."""
    from stock_agent import score_backtest_korea20_agent as backtester
    summary = backtester.main()
    today = date.fromisoformat(state['run_date'])
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    (STATE_DIR / 'backtest_week.txt').write_text(
        '{0}-W{1:02d}'.format(*today.isocalendar()[:2]), encoding='utf-8')
    return {'backtest': summary}


# 보고서 본문을 만들고 표준출력에 찍는다.
def report_node(state: AgentState) -> dict:
    """KRX 대조 상태를 세고 build_report 로 본문을 만든다."""
    krx: dict[str, int] = {}
    for r in state['results']:
        status = (r.get('krx_check') or {}).get('status', '미확인')
        krx[status] = krx.get(status, 0) + 1
    asof = datetime.fromisoformat(state['started_at']).strftime('%Y-%m-%d %H:%M:%S')
    report = build_report(asof, state['picks'], state['holdings'], state.get('backtest'), krx)
    print(report)
    return {'report': report, 'krx_summary': krx}


# 메일용 상세 보고서(HTML)를 파일로 남긴다. 예약 작업이 이 파일을 Gmail 로 옮긴다.
def email_node(state: AgentState) -> dict:
    """오늘의 주식 공부 주제를 고르고 웹 검색 링크를 붙여 build_email_html 결과를 파일로 저장한다.

    웹 검색이 실패해도 메일 파일은 만든다(링크 칸에 실패 이유를 적는다).
    """
    day = date.fromisoformat(state['run_date'])
    topic = pick_learning_topic(day)
    learning = dict(topic=topic, **fetch_learning_links(topic[0]))
    asof = datetime.fromisoformat(state['started_at']).strftime('%Y-%m-%d %H:%M:%S')
    small = run_small_budget(state.get('results') or [])     # B(소액 선별) — 2026-12-13 오케스트레이터에 구현
    body = build_email_html(asof, state.get('results') or [], state['picks'], state['holdings'],
                            state.get('krx_summary') or {}, learning, state.get('backtest'), latest_validation(),
                            small)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    path = STATE_DIR / f"email_{state['run_date']}.html"
    path.write_text(body, encoding='utf-8')
    print(json.dumps(dict(email_html=str(path.relative_to(ROOT)), chars=len(body), learning_topic=topic[0],
                          learning_links=len(learning['links']), learning_error=learning['error']), ensure_ascii=False))
    return {'learning': learning, 'email_path': str(path.relative_to(ROOT)), 'small': small}


def route_after_report(state: AgentState) -> str:
    """분기: 저장 켬이면 'save', 저장 끔·발송 켬이면 'send', 둘 다 끔이면 'end'(미리보기)."""
    if SAVE_TO_DB:
        return 'save'
    return 'send' if SEND_TELEGRAM else 'end'


def route_after_save(state: AgentState) -> str:
    """분기: 저장 뒤 SEND_TELEGRAM 이 True 면 'send', 아니면 'end'."""
    return 'send' if SEND_TELEGRAM else 'end'


def build_document(state: AgentState) -> dict:
    """3중 저장할 MongoDB 문서(등록 Attribute 와 1:1)를 만든다. 감사·링크 키는 save_triple 이 채운다."""
    started = datetime.fromisoformat(state['started_at'])
    return dict(run_date=state['run_date'], run_at_kst=started.strftime('%Y-%m-%d %H:%M:%S'),
                pass_line=PASS_A, hard_exclusion_applied=False,
                selection_status='조건부 통과(하드 제외 미확인)',
                picks=state['picks'], holdings=state['holdings'],
                krx_summary=state.get('krx_summary') or {},
                backtest=state.get('backtest') or None, report=state['report'],
                small_budget=state.get('small') or None)              # B 결과(2026-12-13 추가)


# MariaDB 실행이력 + MongoDB 문서 + sp_object_execution_link 를 한 번에 저장한다.
def save_node(state: AgentState) -> dict:
    """korea_daily_report_agent.save_triple 을 이 컬렉션 값으로 호출한다.

    실패하면 그 안에서 MariaDB rollback 과 MongoDB 보상 삭제가 끝나고, 예외로 그래프가 멈춰 발송하지 않는다.
    """
    from stock_agent.korea_daily_report_agent import save_triple
    saved = save_triple(build_document(state), COLLECTION, OBJECT_CODE, PROGRAM_ID)
    print(json.dumps(dict(saved=saved), ensure_ascii=False, default=str))
    return {'saved': saved}


# 텔레그램 발송. 같은 날 이미 보냈으면 다시 보내지 않는다.
def send_node(state: AgentState) -> dict:
    """날짜 표식을 확인하고 korea_daily_report_agent.send_report 로 보낸 뒤 표식을 남긴다.

    저장했으면 같은 문서에 sent_message_ids·sent_at_kst·updated_* 를 기록한다(실제 수정이므로 updated_* 포함).
    """
    from stock_agent.korea_daily_report_agent import send_report
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    marker = STATE_DIR / f"sent_{state['run_date']}.json"
    if marker.exists():
        return {'sent': dict(skipped='이미 발송됨', marker=str(marker.relative_to(ROOT)))}
    ids = send_report(state['report'])
    marker.write_text(json.dumps(dict(message_ids=ids, sent_at=datetime.now(KST).isoformat()),
                                 ensure_ascii=False), encoding='utf-8')
    if state.get('saved'):
        from stock_agent.korea_daily_report_agent import ACTOR, open_mongodb
        mongodb = open_mongodb()
        try:
            now = datetime.now(KST)
            mongodb.get_collection(COLLECTION).update_one(
                {'_id': state['saved']['document_id']},
                {'$set': {'sent_message_ids': ids, 'sent_at_kst': now.strftime('%Y-%m-%d %H:%M:%S'),
                          'updated_dt': now, 'updated_by': ACTOR}})
        finally:
            mongodb.close()
    return {'sent': dict(message_ids=ids)}


# 키 확인 → (키 없음 | 채점 → 판정 → 보유 점검 → (주 1회 백테스트) → 보고서 → (저장) → (발송)) 으로 분기한다.
def build_app(conn):
    """오케스트레이션 단계를 노드로 잇고 실행 상태를 SQLite에 저장한다.

    분기 네 곳:
      check_keys 뒤     — 키가 없으면 이유만 남기고 종료.
      check_holdings 뒤 — 백테스트 요일이고 이번 주 미실행이면 run_backtest 를 거친다.
      build_email 뒤    — SAVE_TO_DB 면 save_triple, 아니면 SEND_TELEGRAM 여부로 발송/종료.
      save_triple 뒤    — SEND_TELEGRAM 이 True 일 때만 send_telegram.
    """
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.graph import END, StateGraph
    workflow = StateGraph(AgentState)
    workflow.add_node('check_keys', keys_node)
    workflow.add_node('report_missing_keys', missing_node)
    workflow.add_node('score_korea', score_node)
    workflow.add_node('judge_pick_a', judge_node)
    workflow.add_node('check_holdings', holdings_node)
    workflow.add_node('run_backtest', backtest_node)
    workflow.add_node('build_report', report_node)
    workflow.add_node('build_email', email_node)
    workflow.add_node('save_triple', save_node)
    workflow.add_node('send_telegram', send_node)
    workflow.set_entry_point('check_keys')
    workflow.add_conditional_edges('check_keys', route_after_keys,
                                   {'missing': 'report_missing_keys', 'run': 'score_korea'})
    workflow.add_edge('report_missing_keys', END)
    workflow.add_edge('score_korea', 'judge_pick_a')
    workflow.add_edge('judge_pick_a', 'check_holdings')
    workflow.add_conditional_edges('check_holdings', route_after_holdings,
                                   {'backtest': 'run_backtest', 'report': 'build_report'})
    workflow.add_edge('run_backtest', 'build_report')
    workflow.add_edge('build_report', 'build_email')
    workflow.add_conditional_edges('build_email', route_after_report,
                                   {'save': 'save_triple', 'send': 'send_telegram', 'end': END})
    workflow.add_conditional_edges('save_triple', route_after_save,
                                   {'send': 'send_telegram', 'end': END})
    workflow.add_edge('send_telegram', END)
    return workflow.compile(checkpointer=SqliteSaver(conn))


def main(thread_id: str | None = None) -> dict:
    """그래프를 실행하고 최종 상태 요약(JSON)을 출력한 뒤 돌려준다.

    thread_id 를 주지 않으면 실행마다 새 ID(이전 체크포인트를 조용히 재사용하지 않음).
    중단된 실행을 이어 돌리려면 출력된 thread_id 를 넘긴다.
    """
    now = datetime.now(KST)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = {'configurable': {'thread_id': thread_id or f'orchestrator-{uuid4()}'}}
    with closing(sqlite3.connect(STATE_DIR / 'checkpoints.sqlite', check_same_thread=False)) as conn:
        app = build_app(conn)
        inputs = {'started_at': now.isoformat(), 'run_date': now.date().isoformat()}
        result = app.invoke(None if app.get_state(config).next else inputs, config)
    summary = dict(thread_id=config['configurable']['thread_id'],
                   save_to_db=SAVE_TO_DB, send_telegram=SEND_TELEGRAM,
                   picks=[p for p in result.get('picks') or [] if p['status'] == '조건부 통과'],
                   holdings=result.get('holdings') or [],
                   backtest_ran=bool(result.get('backtest')),
                   saved=result.get('saved'),
                   sent=result.get('sent'),
                   email_path=result.get('email_path'))
    print(json.dumps(summary, ensure_ascii=False, default=str))
    return summary


if __name__ == '__main__':
    main()
