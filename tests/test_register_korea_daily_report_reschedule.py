"""crontab/register_korea_daily_report_agent.py 의 rescheduled() 테스트 (2026-12-13).

07:00 예약 한 줄만 08:10 으로 바꾸고 다른 줄은 그대로 두는지, 조건이 다르면 멈추는지 검사한다.
crontab 명령은 실행하지 않는다(순수 함수만 검사).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    'register_korea_daily_report_agent', ROOT / 'crontab' / 'register_korea_daily_report_agent.py')
reg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reg)

OTHER = '30 6 * * * /usr/bin/true # other-job'


def test_reschedule_replaces_only_our_line():
    text = '\n'.join([OTHER, 'CRON_TZ=Asia/Seoul', reg.OLD_ENTRY, ''])
    out = reg.rescheduled(text)
    assert out == '\n'.join([OTHER, 'CRON_TZ=Asia/Seoul', reg.ENTRY, ''])
    assert reg.ENTRY.startswith('10 8 * * * ') and reg.OLD_ENTRY.startswith('0 7 * * * ')


@pytest.mark.parametrize('text', [
    '',                                                        # 예약 없음
    OTHER + '\n',                                              # 우리 줄 없음
    reg.OLD_ENTRY + '\n' + reg.OLD_ENTRY + '\n',               # 2건(중복)
    reg.OLD_ENTRY.replace('0 7', '5 7', 1) + '\n',             # 사람이 바꾼 다른 시각
])
def test_reschedule_rejects_unexpected_crontab(text):
    """잘못된 입력: 07:00 줄이 정확히 1건이 아니면 손대지 않고 ValueError."""
    with pytest.raises(ValueError):
        reg.rescheduled(text)


def test_commented_old_line_is_not_target():
    """주석 처리된 줄은 대상이 아니다."""
    with pytest.raises(ValueError):
        reg.rescheduled('# ' + reg.OLD_ENTRY + '\n')


# ---------------------------------------------------------------------------
# LangGraph 전환(2026-12-13) 검증 — crontab 명령은 가짜로 바꿔 실제 예약을 건드리지 않는다.
# ---------------------------------------------------------------------------
def test_plan_rejects_invalid_mode_and_install_conflict():
    with pytest.raises(ValueError):
        reg.plan('delete', '')                                   # 잘못된 모드
    with pytest.raises(ValueError):
        reg.plan('install', reg.OLD_ENTRY + '\n')                # 이미 우리 줄이 있으면 충돌
    assert reg.plan('install', OTHER + '\n') == OTHER + '\n' + reg.TZ_LINE + '\n' + reg.ENTRY + '\n'


@pytest.mark.parametrize('state,expected', [
    ({'matches': [reg.ENTRY], 'mode': 'reschedule'}, 'already'),
    ({'matches': [reg.OLD_ENTRY], 'mode': 'reschedule-preview'}, 'preview'),
    ({'matches': [], 'mode': 'preview'}, 'preview'),
    ({'matches': [reg.OLD_ENTRY], 'mode': 'reschedule'}, 'apply'),
    ({'matches': [], 'mode': 'install'}, 'apply'),
])
def test_route_after_inspect(state, expected):
    assert reg.route_after_inspect(state) == expected


def test_build_app_has_expected_nodes():
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        nodes = set(reg.build_app(conn).get_graph().nodes)
    assert {'inspect_crontab', 'report_already_registered', 'report_preview', 'plan_change',
            'backup_crontab', 'apply_crontab', 'verify_crontab'} <= nodes


class _FakeCrontab:
    """crontab -l / crontab - 를 흉내 내는 가짜. 실제 예약을 바꾸지 않는다."""

    def __init__(self, text: str):
        self.text, self.writes = text, []

    def run(self, args, **kwargs):
        import subprocess
        if args == ['crontab', '-l']:
            return subprocess.CompletedProcess(args, 0, stdout=self.text, stderr='')
        if args == ['crontab', '-']:
            self.writes.append(kwargs['input'])
            self.text = kwargs['input']
            return subprocess.CompletedProcess(args, 0, stdout='', stderr='')
        raise AssertionError(f'예상하지 못한 명령: {args}')


def _run_graph(monkeypatch, tmp_path, mode: str, text: str):
    import sqlite3
    from contextlib import closing
    fake = _FakeCrontab(text)
    monkeypatch.setattr(reg.subprocess, 'run', fake.run)
    monkeypatch.setattr(reg.pwd, 'getpwuid', lambda _uid: type('P', (), {'pw_name': reg.ACCOUNT}))
    monkeypatch.setattr(reg.Path, 'home', staticmethod(lambda: tmp_path))
    monkeypatch.setattr(reg, 'LOG_DIR', tmp_path / 'logs')
    with closing(sqlite3.connect(':memory:', check_same_thread=False)) as conn:
        out = reg.build_app(conn).invoke({'started_at': '2026-12-13T04:20:00+09:00', 'mode': mode},
                                         {'configurable': {'thread_id': f't-{mode}'}})
    return out, fake


def test_graph_reschedule_preview_does_not_write(monkeypatch, tmp_path):
    text = '\n'.join([OTHER, reg.TZ_LINE, reg.OLD_ENTRY, ''])
    out, fake = _run_graph(monkeypatch, tmp_path, 'reschedule-preview', text)
    assert out['result']['status'] == '미리보기' and fake.writes == []


def test_graph_reschedule_writes_backup_and_verifies(monkeypatch, tmp_path):
    text = '\n'.join([OTHER, reg.TZ_LINE, reg.OLD_ENTRY, ''])
    out, fake = _run_graph(monkeypatch, tmp_path, 'reschedule', text)
    assert out['result']['status'] == '적용 완료'
    assert fake.writes == ['\n'.join([OTHER, reg.TZ_LINE, reg.ENTRY, ''])]
    assert (tmp_path / 'crontab_backup_20261213_042000.txt').read_text(encoding='utf-8') == text


def test_graph_already_registered_is_noop(monkeypatch, tmp_path):
    out, fake = _run_graph(monkeypatch, tmp_path, 'reschedule', reg.ENTRY + '\n')
    assert out['result']['status'] == '이미 동일' and fake.writes == []
