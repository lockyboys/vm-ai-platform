"""보유 종목 조치 조건 자동 조회 테스트 (2026-12-13).

대상
- global_stock_agent.parse_reit_release / fetch_reit_ffo_occupancy  (SEC EDGAR, 킴코 리얼티 FFO·임대율)
- korea_daily_report_agent.net_income_row / parse_corp_code / fetch_net_income_trend  (DART, iM금융지주 순이익)
- stock_orchestrator_agent.im_condition_note / kim_condition_note / condition_notes  (판정 문구)

외부 호출(SEC·DART)은 하지 않는다. 네트워크 함수는 monkeypatch 로 가짜 응답을 넣는다.
잘못된 입력(None·빈 응답·키 미설정·문구 불일치)에서 '미확인'으로 떨어지는지도 확인한다.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from stock_agent import global_stock_agent as gsa  # noqa: E402
from stock_agent import korea_daily_report_agent as kdr  # noqa: E402
from stock_agent import stock_orchestrator_agent as orch  # noqa: E402

# Kimco 2026 3분기 보도자료(kim-ex99_1.htm)와 같은 문장 형태의 가짜 본문.
RELEASE = ("<html><p>Raises 2026 FFO outlook to $1.84 to $1.86 per diluted share.</p>"
           "<p>FFO was $318.5&nbsp;million, or $0.47 per diluted share, compared to $296.1 million, "
           "or $0.44 per diluted share, for the third quarter of 2025.</p>"
           "<p>Pro-rata portfolio occupancy increased 20 basis points sequentially to 96.6%.</p></html>")


# ---------------------------------------------------------------------------
# SEC: 보도자료 파싱
# ---------------------------------------------------------------------------
def test_parse_reit_release_reads_quarter_not_outlook():
    out = gsa.parse_reit_release(RELEASE)
    assert out == {'ffo': 0.47, 'ffo_prev': 0.44, 'occupancy': 96.6}   # 전망치 1.86 을 읽지 않는다


def test_parse_reit_release_bad_input_is_unknown():
    assert gsa.parse_reit_release(None) == {'ffo': None, 'ffo_prev': None, 'occupancy': None}
    assert gsa.parse_reit_release('<p>no numbers here</p>')['ffo'] is None


def test_parse_reit_release_skips_net_income_eps():
    """재현(2026-12-13 실제 Kimco 3분기 문장): 첫 'FFO' 뒤 400자 안의 순이익 EPS($0.41·$0.19)를 FFO 로 읽던 오류."""
    real = ('<p>Delivered 6.8% growth in Funds From Operations* ("FFO") per diluted share to $0.47.</p>'
            '<p>Net income available to the company\'s common shareholders for the third quarter of 2026 was '
            '$276.0 million, or $0.41 per diluted share, compared to $129.4 million, or $0.19 per diluted share, '
            'for the third quarter of 2025.</p>'
            '<p>FFO was $316.2 million, or $0.47 per diluted share, for the third quarter of 2026, compared to '
            '$300.3 million, or $0.44 per diluted share, for the third quarter of 2025.</p>'
            '<p>Reached record portfolio occupancy of 96.6%, while small-shop occupancy matched 92.9%.</p>')
    assert gsa.parse_reit_release(real) == {'ffo': 0.47, 'ffo_prev': 0.44, 'occupancy': 96.6}
    assert gsa.parse_reit_release(real.split('<p>Net income')[0])['ffo'] == 0.47   # 'per diluted share to $X' 대체 문장


def test_fetch_reit_requires_user_agent(monkeypatch):
    monkeypatch.setattr(gsa, 'sec_user_agent', lambda: '')
    out = gsa.fetch_reit_ffo_occupancy('879101')
    assert out == {'releases': [], 'error': 'SEC_USER_AGENT 미설정'}


def test_fetch_reit_picks_earnings_8k_only(monkeypatch):
    """items 에 2.02 가 있는 8-K 만 열고, ex99 보도자료에서 값을 읽는다."""
    submissions = {'filings': {'recent': {
        'form': ['8-K', '8-K', '10-Q', '8-K'],
        'items': ['5.07', '2.02,9.01', '', '2.02,9.01'],
        'accessionNumber': ['0001-26-000001', '0001-26-000002', '0001-26-000003', '0001-26-000004'],
        'filingDate': ['2026-11-20', '2026-10-30', '2026-10-30', '2026-07-31']}}}
    older = RELEASE.replace('$0.47', '$0.46').replace('96.6%', '96.4%')
    calls = []

    def fake_get(url):
        calls.append(url)
        if url.endswith('.json') and 'submissions' in url:
            return json.dumps(submissions).encode()
        if url.endswith('index.json'):
            return json.dumps({'directory': {'item': [{'name': 'kim-20261030.htm'},
                                                      {'name': 'kim-ex99_1.htm'}]}}).encode()
        return (RELEASE if '000126000002' in url else older).encode()

    monkeypatch.setattr(gsa, 'sec_user_agent', lambda: 'test-agent')
    monkeypatch.setattr(gsa, 'sec_get', fake_get)
    out = gsa.fetch_reit_ffo_occupancy('879101')
    assert out['error'] is None
    assert [r['filing_date'] for r in out['releases']] == ['2026-10-30', '2026-07-31']
    assert out['releases'][0]['ffo'] == 0.47 and out['releases'][1]['occupancy'] == 96.4
    assert not any('000126000001' in c for c in calls)         # 5.07 공시는 열지 않는다
    assert out['releases'][0]['url'].endswith('/879101/000126000002/kim-ex99_1.htm')


def test_fetch_reit_submissions_failure_is_reported(monkeypatch):
    def boom(url):
        raise OSError('down')
    monkeypatch.setattr(gsa, 'sec_user_agent', lambda: 'test-agent')
    monkeypatch.setattr(gsa, 'sec_get', boom)
    out = gsa.fetch_reit_ffo_occupancy('879101')
    assert out['releases'] == [] and out['error'].startswith('submissions 조회 실패')


# ---------------------------------------------------------------------------
# DART: 순이익 추이
# ---------------------------------------------------------------------------
def test_net_income_row_uses_cfs_cumulative():
    rows = [dict(fs_div='OFS', account_nm='당기순이익', thstrm_add_amount='1', frmtrm_add_amount='2'),
            dict(fs_div='CFS', account_nm='당기순이익(손실)', thstrm_amount='120,700,000,000',
                 thstrm_add_amount='416,300,000,000', frmtrm_add_amount='431,700,000,000')]
    assert kdr.net_income_row(rows) == (416_300_000_000.0, 431_700_000_000.0)
    assert kdr.net_income_row(None) == (None, None)


def test_parse_corp_code_exact_match_only():
    xml = ('<result><list><corp_code>00000001</corp_code><stock_code>139131</stock_code></list>'
           '<list><corp_code>00000002</corp_code><stock_code>139130</stock_code></list></result>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('CORPCODE.xml', xml)
    assert kdr.parse_corp_code(buf.getvalue(), '139130') == '00000002'
    assert kdr.parse_corp_code(buf.getvalue(), '999999') is None


def test_fetch_net_income_trend_without_key(monkeypatch):
    monkeypatch.delenv('DART_API_KEY', raising=False)
    assert kdr.fetch_net_income_trend('139130') == {'reports': [], 'error': 'DART 키 미설정'}


def test_fetch_net_income_trend_two_latest(monkeypatch):
    monkeypatch.setenv('DART_API_KEY', 'dummy')
    monkeypatch.setattr(kdr, 'find_corp_code', lambda code: '00000002')
    data = {'11014': ('416300000000', '431700000000'), '11013': ('100', '90')}   # 반기는 자료 없음

    def fake_dart(path, params):
        pair = data.get(params['reprt_code'])
        if not pair:
            return {'status': '013', 'list': []}
        return {'list': [dict(fs_div='CFS', account_nm='당기순이익',
                              thstrm_add_amount=pair[0], frmtrm_add_amount=pair[1])]}

    monkeypatch.setattr(kdr.score_korea20_agent, 'dart', fake_dart)
    out = kdr.fetch_net_income_trend('139130', year=2026)
    assert [r['period'] for r in out['reports']] == ['2026 3분기', '2026 1분기']
    assert out['reports'][0]['yoy_pct'] == -3.57 and out['reports'][1]['yoy_pct'] == 11.11


# ---------------------------------------------------------------------------
# 오케스트레이터: 판정 문구
# ---------------------------------------------------------------------------
def test_im_condition_note_states():
    dec = lambda p, y: dict(period=p, this=4.163e11, prev=4.317e11, yoy_pct=y)  # noqa: E731
    assert '감소 지속' in orch.im_condition_note({'reports': [dec('2026 3분기', -3.57), dec('2026 반기', -1.0)]})
    assert '최근 감소' in orch.im_condition_note({'reports': [dec('2026 3분기', -3.57), dec('2026 반기', 2.0)]})
    assert '감소 아님' in orch.im_condition_note({'reports': [dec('2026 3분기', 1.0)]})
    assert '4,163억원' in orch.im_condition_note({'reports': [dec('2026 3분기', -3.57)]})
    assert orch.im_condition_note(None).startswith('조치 조건(순이익 감소 지속) 미확인')


def test_kim_condition_note_states():
    cur = dict(ffo=0.47, ffo_prev=0.44, occupancy=96.6, filing_date='2026-10-30')
    up_prev = dict(ffo=0.46, occupancy=96.4)
    down_prev = dict(ffo=0.49, occupancy=96.9)
    assert '동반 하락 아님' in orch.kim_condition_note({'releases': [cur, up_prev]})
    assert '동반 하락 — 조건 충족' in orch.kim_condition_note({'releases': [cur, down_prev]})
    assert '직전 분기 비교 미확인' in orch.kim_condition_note({'releases': [cur]})
    assert 'SEC_USER_AGENT 미설정' in orch.kim_condition_note({'releases': [], 'error': 'SEC_USER_AGENT 미설정'})


def test_condition_notes_uses_extra():
    extra = {'139130': {'reports': [dict(period='2026 3분기', this=4.163e11, prev=4.317e11, yoy_pct=-3.57)]},
             'KIM': {'releases': [], 'error': 'x'}}
    notes = orch.condition_notes([], extra)
    assert '2026 3분기' in notes['139130'] and '미확인 — x' in notes['KIM']
