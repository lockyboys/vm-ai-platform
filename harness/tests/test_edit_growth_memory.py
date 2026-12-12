# =============================================================================
# File Name   : harness/tests/test_edit_growth_memory.py
# Purpose     : 수정 회고 저장(잘된 점·잘못한 점·교훈), 사전 회상(Recall),
#               반복 실수 학습 및 이력 불변 보존 회귀 테스트
# =============================================================================

from __future__ import annotations

from harness.mcp.tools import edit_growth_memory


def test_save_and_recall_retrospective_with_mistakes_and_rules(monkeypatch, tmp_path) -> None:
    jsonl_path = tmp_path / "edit_retrospectives.jsonl"
    monkeypatch.setattr(edit_growth_memory, "FALLBACK_JSONL_PATH", jsonl_path)
    monkeypatch.setattr(edit_growth_memory, "_mongo_collection", lambda: None)

    first = edit_growth_memory.save_edit_retrospective(
        file_path="harness/mcp/sps_harness_server.py",
        outcome="ROLLED_BACK",
        went_well=["dry-run으로 파일 손상 없이 변경 지점 확인"],
        went_wrong=["패치 컨텍스트 줄 번호가 맞지 않아 적용 실패"],
        root_cause="문맥 앵커를 좁히지 않고 긴 diff 구간을 한 번에 보냄",
        learned_rules=["패치 대상 주변 3~5줄만 문맥으로 지정한다"],
        tags=["patch_context_mismatch"],
    )
    assert first["saved"] is True
    assert first["recurrence_count"] == 1
    assert first["evolved_to_guard_rule"] is False

    second = edit_growth_memory.save_edit_retrospective(
        file_path="harness/mcp/sps_harness_server.py",
        outcome="FAILED",
        went_wrong=["패치 컨텍스트 줄 번호가 맞지 않아 적용 실패"],
        root_cause="문맥 앵커를 좁히지 않고 긴 diff 구간을 한 번에 보냄",
        tags=["patch_context_mismatch"],
    )
    assert second["recurrence_count"] == 2
    assert second["evolved_to_guard_rule"] is True

    recalled = edit_growth_memory.recall_before_edit("harness/mcp/sps_harness_server.py")
    assert recalled["exact_file_history_count"] == 2
    assert len(recalled["past_mistakes"]) == 2
    assert "패치 대상 주변 3~5줄만 문맥으로 지정한다" in recalled["learned_rules"]
    assert len(recalled["evolved_guard_warnings"]) == 1


def test_history_is_never_deleted_and_growth_summary_aggregates(monkeypatch, tmp_path) -> None:
    jsonl_path = tmp_path / "edit_retrospectives.jsonl"
    monkeypatch.setattr(edit_growth_memory, "FALLBACK_JSONL_PATH", jsonl_path)
    monkeypatch.setattr(edit_growth_memory, "_mongo_collection", lambda: None)

    edit_growth_memory.save_edit_retrospective(
        file_path="harness/mcp/tools/backup_tools.py",
        outcome="SUCCESS",
        went_well=["별칭 제거 후 관련 테스트 전부 통과"],
        learned_rules=["제거 전 전체 참조 검색 수행"],
    )
    edit_growth_memory.save_edit_retrospective(
        file_path="harness/mcp/tools/backup_tools.py",
        outcome="PARTIAL",
        went_well=["핵심 검증 로직 개선 유지"],
        went_wrong=["무관한 유틸 함수까지 함께 수정해 일부 원복됨"],
        root_cause="수정 범위를 호출부 단위로 좁히지 않음",
        learned_rules=["수정 대상 함수 외 인접 함수 동시 변경 자제"],
    )

    summary = edit_growth_memory.growth_summary()
    assert summary["total_retrospectives"] == 2
    assert summary["outcome_breakdown"]["SUCCESS"] == 1
    assert summary["outcome_breakdown"]["PARTIAL"] == 1
    assert summary["total_learned_rules"] == 2
    # 과거 기록을 지우지 않고 원본 라인이 모두 보존되는지 확인
    lines = [line for line in jsonl_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 2


def test_automatic_edit_outcome_records_rollback_and_success(monkeypatch, tmp_path) -> None:
    jsonl_path = tmp_path / "edit_retrospectives.jsonl"
    monkeypatch.setattr(edit_growth_memory, "FALLBACK_JSONL_PATH", jsonl_path)
    monkeypatch.setattr(edit_growth_memory, "_mongo_collection", lambda: None)

    created = edit_growth_memory.record_automatic_edit_outcome(
        tool_name="apply_source_proposal",
        file_paths=["harness/mcp/tools/write_tools.py"],
        result={
            "applied": False,
            "rolled_back": True,
            "reason": "pytest failed: 1 regression",
            "tests_total": 10,
            "tests_passed_before": 10,
            "tests_passed_after": 9,
        },
    )
    assert len(created) == 1
    assert created[0]["record"]["outcome"] == "ROLLED_BACK"
    assert created[0]["record"]["went_wrong"]
    assert created[0]["record"]["learned_rules"]


def test_edit_growth_guard_off_and_audit_modes(tmp_path, monkeypatch):
    """off 모드는 경고를 건너뛰고, audit 모드는 경고를 반환하되 수정을 허용한다."""
    from harness.mcp.tools import edit_growth_memory as egm

    monkeypatch.setattr(egm, "FALLBACK_JSONL_PATH", tmp_path / "retro.jsonl")
    monkeypatch.setattr(egm, "_mongo_collection", lambda: None)

    # 동일 패턴 실수 2회 누적 -> recurrence_count >= 2 승격
    for _ in range(2):
        egm.save_edit_retrospective(
            file_path="harness/mcp/sample.py",
            outcome="FAILED",
            went_wrong=["구문 오류 발생"],
            root_cause="닫는 괄호 누락",
            learned_rules=["수정 후 ast.parse 확인"],
            tags=["syntax"],
        )

    off_res = egm.check_edit_growth_guard("harness/mcp/sample.py", mode="off")
    assert off_res["allowed"] is True
    assert off_res["warnings"] == []

    audit_res = egm.check_edit_growth_guard("harness/mcp/sample.py", mode="audit")
    assert audit_res["allowed"] is True
    assert len(audit_res["warnings"]) >= 1


def test_edit_growth_guard_enforce_blocks_until_acknowledged(tmp_path, monkeypatch):
    """enforce 모드는 반복 실수 경고가 있으면 차단하고, acknowledged_guard=True일 때만 허용한다."""
    import pytest
    from harness.mcp.tools import edit_growth_memory as egm

    monkeypatch.setattr(egm, "FALLBACK_JSONL_PATH", tmp_path / "retro.jsonl")
    monkeypatch.setattr(egm, "_mongo_collection", lambda: None)

    for _ in range(2):
        egm.save_edit_retrospective(
            file_path="harness/mcp/critical.py",
            outcome="ROLLED_BACK",
            went_wrong=["테스트 실패로 롤백"],
            root_cause="반환 스키마 불일치",
            learned_rules=["반환 키 계약 테스트 선행"],
            tags=["schema"],
        )

    with pytest.raises(PermissionError, match="EDIT_GROWTH_GUARD:enforce"):
        egm.check_edit_growth_guard("harness/mcp/critical.py", mode="enforce")

    ok_res = egm.check_edit_growth_guard(
        "harness/mcp/critical.py",
        mode="enforce",
        acknowledged_guard=True,
    )
    assert ok_res["allowed"] is True
    assert ok_res["acknowledged_guard"] is True
