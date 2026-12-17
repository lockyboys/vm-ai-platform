"""crontab/disable_global_stock_agent_cron_agent.py 테스트 (2026-12-13). 실제 crontab 은 건드리지 않는다."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from crontab import disable_global_stock_agent_cron_agent as agent  # noqa: E402

OTHER = "30 7 * * * cd /data/vm_project && echo other"
KOREA = "10 8 * * * korea # sps-korea-daily-report-agent"


def test_disabled_only_prefixes_target():
    text = "\n".join(["CRON_TZ=Asia/Seoul", OTHER, agent.TARGET, KOREA, ""])
    out = agent.disabled(text).split("\n")
    assert out == ["CRON_TZ=Asia/Seoul", OTHER, "#" + agent.TARGET, KOREA, ""]   # 다른 줄 그대로


@pytest.mark.parametrize("text", ["", OTHER, "\n".join([agent.TARGET, agent.TARGET])])
def test_disabled_rejects_missing_or_duplicate(text):
    with pytest.raises(ValueError):
        agent.disabled(text)


def test_route_already_and_preview_and_apply():
    done = "\n".join([OTHER, agent.DISABLED])
    live = "\n".join([OTHER, agent.TARGET])
    assert agent.route_after_inspect({'old': done, 'mode': 'apply'}) == 'already'
    assert agent.route_after_inspect({'old': live, 'mode': 'preview'}) == 'preview'
    assert agent.route_after_inspect({'old': live, 'mode': 'apply'}) == 'apply'


def test_inspect_rejects_bad_mode():
    with pytest.raises(ValueError):
        agent.inspect_node({'mode': 'delete'})
