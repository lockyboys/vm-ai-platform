# =============================================================================
# File Name   : stock_agent/fix_value_pool_krx200_20261213.py
# Purpose     : 가치 20점의 비교 모집단을 'KODEX200 상위 30종목'에서
#               'KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사)'으로 바꾸는 1회용 수정 스크립트.
# Author      : Claude
# Created     : 2026-12-13
# 근거        : 2026-12-13 17:31 kis_kospi200_continuation_probe.py 실행 결과 — KIS ETF 구성종목시세는
#               etf_cnfg_issu_cnt=201 이라고 알려 주면서도 30행만 주고 응답 tr_cont 가 비어 연속조회가 안 된다.
#               그래서 이미 승인된 KRX 공식 Open API(stk_bydd_trd)의 시가총액(MKTCAP)으로 상위 200종목을 고른다.
# 바꾸는 파일 : ① score_korea20_agent.py — krx_top_by_mktcap·build_value_pool_krx200 추가, pool_node 교체
#                  (KRX 실패 시 기존 30종목으로 대체하고 이유를 남김), SOURCE['value'] 를 실제 모집단 이름으로 갱신,
#                  머리 설명의 TODO 를 완료로 고침.
#               ② stock_orchestrator_agent.py — 메일 근거 칸의 가치·밸류에이션 설명과 value_pool_note 를 새 모집단 기준으로.
#               ③ korea_daily_report_agent.py — 저장 문서의 value_pool 설명 문구.
# 동작        : 모든 옛 문자열이 파일마다 정확히 1번씩 있을 때만 .bak 백업 → 치환 → 재확인. 하나라도 어긋나면 아무것도 쓰지 않는다.
# =============================================================================
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent

NEW_POOL_FUNCS = '''


# ---------------------------------------------------------------------------
# 2026-12-13 추가: KRX 시가총액 상위 200종목 모집단 (KOSPI200 근사)
# ---------------------------------------------------------------------------
KRX_POOL_LABEL = 'KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사)'   # 새 기본 모집단 이름
KIS_POOL_LABEL = 'KODEX200 상위 30종목'                               # KRX 실패 시 대체 모집단 이름
KRX_POOL_SIZE = 200
KRX_POOL_MIN = 150          # 이보다 적게 모이면 모집단으로 쓰지 않고 대체한다
POOL_EXCLUDE_WORDS = ('스팩', '리츠')   # 지수 편입 대상이 아닌 종목 유형(KOSPI200 은 보통주 중심)


def krx_top_by_mktcap(rows: list, bas_dd: str, size: int = KRX_POOL_SIZE) -> list[tuple]:
    """KRX stk_bydd_trd 행에서 그날(bas_dd) 보통주(6자리, 끝자리 0)만 골라 시가총액 큰 순서로 size 개를 돌려준다.

    - 우선주(끝자리 0 이 아님), 스팩·리츠는 뺀다. 시가총액이 없거나 0 이하인 행도 뺀다(지어내지 않음).
    - 반환: [(종목코드, 종목명, 시가총액), ...]
    """
    picked = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get('BAS_DD') != bas_dd:
            continue
        code = str(row.get('ISU_CD') or '').strip()
        name = str(row.get('ISU_NM') or '').strip()
        cap = number(row.get('MKTCAP'))
        if len(code) != 6 or not code.isdigit() or not code.endswith('0'):
            continue
        if any(word in name for word in POOL_EXCLUDE_WORDS) or not cap or cap <= 0:
            continue
        picked.append((code, name, cap))
    picked.sort(key=lambda item: item[2], reverse=True)
    return picked[:size]


def build_value_pool_krx200(client: KisMarketData, krx_key: str, bas_dd: str) -> dict:
    """KRX 시가총액 상위 200종목의 PER·PBR 중앙값을 구한다(종목별 PER·PBR 은 KIS 현재가 API).

    - KRX 조회 실패·행 부족이면 ValueError 를 올려 pool_node 가 기존 30종목 모집단으로 대신하게 한다.
    - 0 이하이거나 조회 실패한 PER·PBR 은 중앙값에서 뺀다(지어내지 않는다).
    """
    reply = krx_openapi_probe.call('/svc/apis/sto/stk_bydd_trd', krx_key, bas_dd)
    data = reply.get('data')
    rows = data.get('OutBlock_1') if isinstance(data, dict) else None
    if not reply.get('ok') or not isinstance(rows, list):
        raise ValueError(f"KRX 조회 실패({reply.get('status') or reply.get('error') or '응답 형식'})")
    top = krx_top_by_mktcap(rows, bas_dd)
    if len(top) < KRX_POOL_MIN:
        raise ValueError(f'KRX 시가총액 행 부족({len(top)}개, 미발표일 수 있음)')
    members, pers, pbrs = [], [], []
    for code, name, cap in top:
        time.sleep(0.06)                                   # KIS 초당 호출 제한 여유
        try:
            info = fetch_price_info(client, code)
        except Exception:
            continue
        members.append(dict(code=code, name=name, per=info['per'], pbr=info['pbr']))
        if info['per'] and info['per'] > 0:
            pers.append(info['per'])
        if info['pbr'] and info['pbr'] > 0:
            pbrs.append(info['pbr'])
    return dict(members=members, label=KRX_POOL_LABEL, source_day=bas_dd,
                per_median=statistics.median(pers) if pers else None, per_samples=len(pers),
                pbr_median=statistics.median(pbrs) if pbrs else None, pbr_samples=len(pbrs))


def collect(client: KisMarketData, key: str, stock: str, corp: str) -> dict:'''

NEW_POOL_NODE = '''def pool_node(state: AgentState) -> dict:
    """가치 비교 모집단의 PER·PBR 중앙값을 구해 상태에 넣는다(2026-12-13 교체).

    1순위: KRX 시가총액 상위 200종목(기준일 = KODEX200 일봉 마지막 날).
    대체: KRX 키 없음·조회 실패·행 부족이면 예전 KODEX200 상위 30종목으로 하고 fallback_reason 을 남긴다.
    근거 출처(SOURCE['value'])를 실제로 쓴 모집단 이름으로 바꿔, 메일·DB 근거에 그대로 찍히게 한다.
    """
    client = _client()
    bench = state.get('bench') or []
    day = bench[-1]['date'].replace('-', '') if bench else None
    krx_key = os.getenv(krx_openapi_probe.KEY_NAME)
    pool, reason = None, None
    if day and krx_key:
        try:
            pool = build_value_pool_krx200(client, krx_key, day)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
    else:
        reason = 'KRX 키 또는 기준일 없음'
    if pool is None:
        pool = build_value_pool(client)
        pool.update(label=KIS_POOL_LABEL, fallback_reason=reason)
    SOURCE['value'] = f"KIS inquire-price PER/PBR + {pool['label']} 중앙값(업종 중앙값 아님)"
    print(json.dumps(dict(value_pool=pool['label'], source_day=pool.get('source_day'),
                          fallback_reason=pool.get('fallback_reason'),
                          members=len(pool['members']),
                          per_median=pool['per_median'], per_samples=pool['per_samples'],
                          pbr_median=pool['pbr_median'], pbr_samples=pool['pbr_samples'],
                          caveat='업종 중앙값이 아님. 대형주 중심 모집단이라 상대 평가로만 해석할 것'),
                     ensure_ascii=False))
    return {'pool': pool}'''

OLD_POOL_NODE = '''def pool_node(state: AgentState) -> dict:
    """KODEX200 상위 30종목의 PER·PBR 중앙값을 구해 상태에 넣는다."""
    pool = build_value_pool(_client())
    print(json.dumps(dict(value_pool='KODEX200 상위 30종목',
                          members=len(pool['members']),
                          per_median=pool['per_median'], per_samples=pool['per_samples'],
                          pbr_median=pool['pbr_median'], pbr_samples=pool['pbr_samples'],
                          caveat='업종 중앙값이 아님. 대형주 편중이라 상대 평가로만 해석할 것'),
                     ensure_ascii=False))
    return {'pool': pool}'''

EDITS = {
    'score_korea20_agent.py': [
        ("\n\ndef collect(client: KisMarketData, key: str, stock: str, corp: str) -> dict:", NEW_POOL_FUNCS),
        (OLD_POOL_NODE, NEW_POOL_NODE),
        ("    'value': 'KIS inquire-price PER/PBR + KODEX200 상위30 중앙값(업종 중앙값 아님)',",
         "    'value': 'KIS inquire-price PER/PBR + KRX 유가증권 시가총액 상위 200종목(KOSPI200 근사) 중앙값(업종 중앙값 아님)',"
         "   # pool_node 가 실제 모집단 이름으로 덮어쓴다"),
        ("  - ★TODO(모집단 교체): '유가증권 일별매매정보'(stk_bydd_trd) 이용신청이 2026-12-10 승인됐으므로,\n"
         "    그 응답의 시가총액(MKTCAP)으로 **시가총액 상위 200종목**을 뽑아 모집단을 교체할 것(미구현).\n"
         "    교체 전까지 가치 20점은 '대형주 30종목 대비 상대 평가'이며 업종 중앙값이 아니다.",
         "  - ✅2026-12-13 모집단 교체 완료: KIS 연속조회로도 30종목만 온다는 것을 확인했고(kis_kospi200_continuation_probe.py),\n"
         "    stk_bydd_trd 의 시가총액(MKTCAP)으로 **시가총액 상위 200종목**(보통주, 스팩·리츠 제외)을 모집단으로 쓴다.\n"
         "    KRX 조회가 실패하면 예전 KODEX200 상위 30종목으로 대신하고 fallback_reason 을 남긴다. 여전히 업종 중앙값은 아니다."),
    ],
    'stock_orchestrator_agent.py': [
        ("    '가치(PER·PBR 할인)': '비교 기준 = KODEX200(069500) 상위 30종목의 PER 중앙값(금융 3사는 PBR 중앙값). KIS ETF 구성종목 API 가 30종목만 '\n"
         "                     '돌려줘서 30종목만 쓴다(업종 중앙값 아님, 대형주 편중). 할인율 = (중앙값 − 종목 PER) ÷ 중앙값. 구간 −10/0/10/20/30% → 0~20점. '\n"
         "                     '배점 검증(score_weight_validation_agent)은 과거 KODEX200 구성을 받을 수 없어 그날 유가증권 모집단 중앙값과 E/P·B/P 순위를 쓴다(기준 다름).',",
         "    '가치(PER·PBR 할인)': '비교 기준 = KRX 유가증권 시가총액 상위 200종목(보통주, 스팩·리츠 제외 — KOSPI200 근사, 공식 구성 아님)의 PER 중앙값'\n"
         "                     '(금융 3사는 PBR 중앙값). 200종목은 KRX 공식 Open API stk_bydd_trd 의 MKTCAP 으로 고르고, 종목별 PER·PBR 은 KIS 현재가 API 로 받는다. '\n"
         "                     'KRX 조회가 실패한 날은 예전 기준(KODEX200 상위 30종목 — KIS ETF 구성종목 API 는 연속조회가 안 돼 30종목만 줌, 2026-12-13 확인)으로 '\n"
         "                     '대신하고 근거 출처에 표시한다. 업종 중앙값 아님. 할인율 = (중앙값 − 종목 PER) ÷ 중앙값. 구간 −10/0/10/20/30% → 0~20점. '\n"
         "                     '배점 검증(score_weight_validation_agent)은 그날 유가증권 모집단 중앙값과 E/P·B/P 순위를 쓴다.',"),
        ("'KODEX200 상위30 중앙값 대비 PER(금융 PBR) 할인율'",
         "'가치 비교 모집단(KRX 시총 상위 200) 중앙값 대비 PER(금융 PBR) 할인율'"),
        ("동종 기준은 A 와 같은 KODEX200 상위30 중앙값 한계.",
         "동종 기준은 A 와 같은 가치 비교 모집단(KRX 시총 상위 200, 업종 중앙값 아님) 한계."),
        ("    \"\"\"오늘 가치 비교 기준(KODEX200 상위30 PER 중앙값)을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). 못 구하면 '미확인'.\"\"\"\n"
         "    for r in results or []:\n"
         "        disc = next((ev.get('값') for ev in r.get('evidence') or [] if ev.get('항목') == '가치'), None)\n"
         "        per = r.get('per')\n"
         "        if r.get('stock') not in FINANCIAL_CODES and isinstance(disc, (int, float)) and per and disc < 100:\n"
         "            return f'오늘 가치 비교 기준: KODEX200 상위 30종목 PER 중앙값 약 {per / (1 - disc / 100):.2f}배(채점 결과에서 역산)'\n"
         "    return '오늘 가치 비교 기준: KODEX200 상위 30종목 PER 중앙값 미확인'",
         "    \"\"\"오늘 가치 비교 기준(실제 쓴 모집단의 PER 중앙값)을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). 못 구하면 '미확인'.\n\n"
         "    모집단 이름은 가치 근거의 출처 문구('… + <모집단> 중앙값(…)')에서 읽는다(2026-12-13 KRX 200 교체).\n"
         "    \"\"\"\n"
         "    for r in results or []:\n"
         "        ev = next((e for e in r.get('evidence') or [] if e.get('항목') == '가치'), None) or {}\n"
         "        disc, per = ev.get('값'), r.get('per')\n"
         "        if r.get('stock') not in FINANCIAL_CODES and isinstance(disc, (int, float)) and per and disc < 100:\n"
         "            return f'오늘 가치 비교 기준: {pool_label(ev.get(\"출처\"))} PER 중앙값 약 {per / (1 - disc / 100):.2f}배(채점 결과에서 역산)'\n"
         "    return '오늘 가치 비교 기준: PER 중앙값 미확인'\n\n\n"
         "def pool_label(source) -> str:\n"
         "    \"\"\"가치 근거 출처 문구에서 모집단 이름을 꺼낸다. 형식이 다르면 '가치 비교 모집단'.\"\"\"\n"
         "    text = str(source or '')\n"
         "    if '+ ' in text and ' 중앙값' in text:\n"
         "        return text.split('+ ', 1)[1].split(' 중앙값', 1)[0]\n"
         "    return '가치 비교 모집단'"),
        ("KODEX200 상위30 PER 중앙값을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). B 밸류 점수에 넘긴다.",
         "가치 비교 모집단(KRX 시총 상위 200, 실패 시 KODEX200 상위 30) PER 중앙값을 채점 결과에서 역산한다(PER ÷ (1 − 할인율)). B 밸류 점수에 넘긴다."),
    ],
    'korea_daily_report_agent.py': [
        ("        value_pool='KODEX200 상위 30종목(업종 중앙값 아님)',",
         "        value_pool='KRX 시가총액 상위 200종목(KOSPI200 근사, KRX 실패 시 KODEX200 상위 30) — 업종 중앙값 아님',"),
        ("    lines.append('※ 가치 점수의 비교 모집단은 KODEX200 상위 30종목(업종 중앙값 아님).')",
         "    lines.append('※ 가치 점수의 비교 모집단은 KRX 시가총액 상위 200종목(KOSPI200 근사, 업종 중앙값 아님).')"),
    ],
}


def main() -> dict:
    """모든 파일의 옛 문자열을 먼저 확인하고, 전부 맞을 때만 백업·치환·재확인한다."""
    texts, counts = {}, {}
    for name, pairs in EDITS.items():
        texts[name] = (HERE / name).read_text(encoding='utf-8')
        counts[name] = [texts[name].count(old) for old, _ in pairs]
    if any(c != [1] * len(EDITS[n]) for n, c in counts.items()):
        result = dict(changed=False, reason='옛 문자열 개수 불일치', counts=counts)
        print(json.dumps(result, ensure_ascii=False))
        return result
    stamp = f'{datetime.now():%Y%m%d_%H%M%S}'
    result = dict(changed=True, files={})
    for name, pairs in EDITS.items():
        path = HERE / name
        text = texts[name]
        for old, new in pairs:
            text = text.replace(old, new)
        compile(text, name, 'exec')                                   # 문법 확인(실패하면 예외로 중단, 아직 안 씀)
        backup = path.with_name(f'{name}.{stamp}.bak')
        shutil.copy2(path, backup)
        path.write_text(text, encoding='utf-8')
        after = path.read_text(encoding='utf-8')
        result['files'][name] = dict(backup=backup.name, verified=all(after.count(n) == 1 for _, n in pairs))
    print(json.dumps(result, ensure_ascii=False))
    return result


if __name__ == '__main__':
    main()
