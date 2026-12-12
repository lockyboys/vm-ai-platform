# tests/test_global_stock_agent_graph.py
# 임시 SQLite와 모의 발송 함수를 사용해 실제 LangGraph의 미리보기·발송 분기와 체크포인트 복원을 검증한다.
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_agent import global_stock_agent as agent  # 2026-12-09 stack_agent → stock_agent 폴더명 변경


# 두 실행 모드의 발송 횟수를 비교하고 SQLite를 다시 열어 최종 본문과 종료 상태를 확인한다.
@pytest.mark.parametrize("preview", [True, False])
def test_graph_delivery_and_checkpoint(tmp_path, monkeypatch, preview):
    monkeypatch.setattr(agent, "ROOT", tmp_path)
    state_dir = tmp_path / "logs" / "global_stock_agent"
    state_dir.mkdir(parents=True)
    analyse = Mock(return_value=([], ["근거 부족"], "미확인"))
    monkeypatch.setattr(agent, "analyse", analyse)
    sender = Mock(return_value={"ok": True, "result": {"message_id": 21}})
    import common.common_function as common
    monkeypatch.setattr(common, "send_telegram_message", sender)
    cfg = {"configurable": {"thread_id": "test"}}
    database = tmp_path / "checkpoints.sqlite"
    with closing(sqlite3.connect(database, check_same_thread=False)) as conn:
        app = agent.build_app(conn)
        result = app.invoke({"started_at": "2026-12-06T07:00:00+09:00", "preview": preview}, cfg)
        assert "분석 보류" in result["report"]
        assert sender.call_count == int(not preview)
        assert (state_dir / "2026-12-06").exists() == (not preview)
    with closing(sqlite3.connect(database, check_same_thread=False)) as conn:
        snapshot = agent.build_app(conn).get_state(cfg)
        assert not snapshot.next
        assert snapshot.values["report"] == result["report"]
    assert analyse.call_count == 1


# 구 크론 경로가 새 main을 사용하고 50만원을 넘으면 가격 가점이 없는지 확인한다.
def test_cron_entry_and_price_boundary():
    import runpy
    path = Path(__file__).resolve().parents[1] / "crontab" / "global_stock_agent.py"
    assert runpy.run_path(str(path))["main"] is agent.main
    assert agent.price_score(500000) == 1
    assert agent.price_score(500001) == 0

# 같은 공시 입력은 동일한 점수와 출처를 남기고, 출처 누락이나 다른 기간은 탈락시킨다.
def test_reproducible_scores_and_missing_evidence():
    rules = agent.score_rules("005930")
    docs = {"공식 IR": "https://example.org/ir"}
    facts = {key: {"inputs": [110, 100], "basis": "공식 IR 표 2", "source_title": "공식 IR",
                   "date": "2026-09-30"} for key in rules}
    facts["entry"]["inputs"] = [110, 100, 130, 100]
    for key in ("value", "payout", "relative", "entry"):
        facts[key]["date"] = "2026-12-04"
    args = ("005930", facts, docs, "2026-09-30", "2026-12-04", {})
    first = agent.score_facts(*args)
    assert first == agent.score_facts(*args)
    assert first[0]["points"] == 12
    assert first[0]["url"] == docs["공식 IR"]
    facts["demand"]["source_title"] = "미확인"
    with pytest.raises(ValueError):
        agent.score_facts(*args)
    facts["demand"].update(source_title="공식 IR", date="2025-09-30")
    with pytest.raises(ValueError):
        agent.score_facts(*args)
