"""LangChain 도구와 LangGraph 기반 SPS 변경 세트 실행을 검증한다."""

import asyncio
import json
import hashlib

import pytest

from harness.mcp.tools import change_set_graph as module
from harness.mcp.tools import orchestrator_tools


def _work_order(*, confirmed=False):
    """테스트에서 공통으로 사용하는 유효한 소스 변경 세트를 반환한다."""
    return {
        "mode": "change_set",
        "change_set_id": "change-001",
        "apply_confirmed": confirmed,
        "patch_text": (
            "--- a/harness/example.py\n"
            "+++ b/harness/example.py\n"
            "@@ -1 +1 @@\n"
            "-OLD = True\n"
            "+OLD = False\n"
        ),
        "test_paths": ["harness/tests/test_example.py"],
        "stage_groups": {
            "source": ["harness/example.py"],
            "tests": [],
            "docs": [],
            "operations": [],
        },
        "activation": {
            "required": False,
            "target": "",
            "method": "none",
            "verification": "pytest",
        },
    }


_BEFORE_SHA = hashlib.sha256(b"OLD = True\n").hexdigest()


@pytest.fixture(autouse=True)
def isolated_source_tree(monkeypatch, tmp_path):
    """기존 모의 테스트도 실제 서버 파일과 증빙을 변경하지 않도록 격리한다."""
    from harness.mcp.tools import patch_tools
    (tmp_path / "harness").mkdir(exist_ok=True)
    (tmp_path / "harness/example.py").write_text("OLD = True\n", encoding="utf-8")
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(patch_tools, "PROJECT_ROOT", tmp_path)


def _patch_receipt(dry_run):
    """모의 도구도 실제 source_patch와 동일한 해시 증빙 계약을 반환한다."""
    return {
        "dry_run": dry_run, "applicable": True, "applied": not dry_run,
        "paths": ["harness/example.py"],
        "before_sha256": {"harness/example.py": _BEFORE_SHA},
        "after_sha256": {"harness/example.py": _BEFORE_SHA},
        "patch_sha256": hashlib.sha256(_work_order()["patch_text"].encode()).hexdigest(),
    }


@pytest.mark.parametrize(
    "mutator",
    [
        lambda value: value.pop("change_set_id"),
        lambda value: value.update(change_set_id="../bad"),
        lambda value: value.update(test_paths=[]),
        lambda value: value["stage_groups"].update(source=[]),
        lambda value: value["stage_groups"].update(tests=["harness/example.py"]),
    ],
)
def test_invalid_change_set_is_rejected_before_mutation(monkeypatch, mutator):
    """잘못된 입력은 patch·테스트·Git 변경 전에 거부해야 한다."""
    work_order = _work_order()
    mutator(work_order)
    patch_calls = []
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda *args, **kwargs: patch_calls.append((args, kwargs)),
    )

    with pytest.raises(ValueError):
        module.run_change_set(work_order, dry_run=True)

    assert patch_calls == []


def test_change_set_dry_run_checks_patch_and_stage_without_mutation(monkeypatch):
    """dry-run은 patch와 정확한 Git 경로만 검사하고 적용하지 않아야 한다."""
    patch_calls = []
    stage_calls = []
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: patch_calls.append(dry_run)
        or {
            "dry_run": dry_run,
            "applicable": True,
            "paths": ["harness/example.py"],
            "before_sha256": {"harness/example.py": _BEFORE_SHA},
            "patch_sha256": hashlib.sha256(_work_order()["patch_text"].encode()).hexdigest(),
        },
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda action, paths=None, dry_run=True: stage_calls.append((list(paths or []), dry_run))
        or {"action": action, "dry_run": dry_run, "requested_paths": list(paths or []), "staged_paths": []},
    )

    result = module.run_change_set(_work_order(), dry_run=True)

    assert result["state"] == "PLANNED"
    assert patch_calls == [True]
    assert stage_calls == [(["harness/example.py"], True)]
    assert result["evidence_path"]


def test_patch_paths_must_match_stage_groups(monkeypatch):
    """모델이 낸 patch 경로와 분리 저장 경로가 다르면 실행을 중단해야 한다."""
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: {
            "dry_run": True,
            "applicable": True,
            "paths": ["harness/other.py"],
        },
    )

    with pytest.raises(ValueError, match="change paths and stage_groups differ"):
        module.run_change_set(_work_order(), dry_run=True)


def test_unknown_stage_patch_group_is_rejected_before_mutation(monkeypatch):
    """선언되지 않은 부분 스테이징 그룹은 소스 변경 전에 거부해야 한다."""
    work_order = _work_order()
    work_order["stage_patch_groups"] = {"unknown": work_order["patch_text"]}
    patch_calls = []
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda *args, **kwargs: patch_calls.append((args, kwargs)),
    )

    with pytest.raises(ValueError, match="stage patch groups"):
        module.run_change_set(work_order, dry_run=True)

    assert patch_calls == []


def test_selected_hunks_stage_after_pytest_in_same_graph(monkeypatch):
    """부분 patch도 별도 API 없이 기존 변경 그래프의 pytest 뒤에 스테이지해야 한다."""
    work_order = _work_order(confirmed=True)
    work_order["stage_patch_groups"] = {"source": work_order["patch_text"]}
    events = []
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: _patch_receipt(dry_run),
    )
    monkeypatch.setattr(
        module,
        "run_pytest_verification",
        lambda paths, title="": events.append("pytest")
        or {"success": True, "exit_code": 0, "results": []},
    )
    monkeypatch.setattr(
        module,
        "git_apply_cached_patch",
        lambda patch_text, expected_paths, dry_run=True: events.append(
            ("stage_patch", dry_run, list(expected_paths)))
        or {"staged_paths": [] if dry_run else list(expected_paths)},
        raising=False,
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda *args, **kwargs: pytest.fail("whole-file git add must not run"),
    )
    monkeypatch.setattr(
        module,
        "_write_change_set_evidence",
        lambda *args: "evidence.json",
    )

    result = module.run_change_set(work_order, dry_run=False)

    assert result["state"] == "STAGED"
    assert events == [
        "pytest",
        ("stage_patch", True, ["harness/example.py"]),
        ("stage_patch", False, ["harness/example.py"]),
    ]


def test_apply_runs_patch_tests_and_separate_git_add(monkeypatch):
    """승인 실행은 patch, pytest, 정확한 source 그룹 저장 순서를 지켜야 한다."""
    patch_calls = []
    stage_calls = []
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: patch_calls.append(dry_run)
        or {
            "dry_run": dry_run,
            "applicable": True,
            "applied": not dry_run,
            "paths": ["harness/example.py"],
            "before_sha256": {"harness/example.py": _BEFORE_SHA},
            "after_sha256": {"harness/example.py": _BEFORE_SHA},
            "patch_sha256": hashlib.sha256(_work_order()["patch_text"].encode()).hexdigest(),
        },
    )
    monkeypatch.setattr(
        module,
        "run_pytest_verification",
        lambda paths, title="": {
            "success": True,
            "exit_code": 0,
            "results": [],
            "pretty_output": "passed",
            "raw_stdout": "",
            "raw_stderr": "",
        },
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda action, paths=None, dry_run=True: stage_calls.append((list(paths or []), dry_run))
        or {
            "dry_run": dry_run,
            "requested_paths": list(paths or []),
            "staged_paths": [] if dry_run else ["harness/example.py"],
        },
    )
    monkeypatch.setattr(
        module,
        "_write_change_set_evidence",
        lambda *args: "evidence.json",
    )

    result = module.run_change_set(_work_order(confirmed=True), dry_run=False)

    assert result["state"] == "STAGED"
    assert patch_calls == [True, False]
    assert stage_calls == [
        (["harness/example.py"], True),
        (["harness/example.py"], False),
    ]
    assert result["staged_groups"]["source"] == ["harness/example.py"]
    assert result["evidence_path"] == "evidence.json"


def test_failed_tests_reverse_patch_and_do_not_stage(monkeypatch):
    """회귀 테스트 실패 시 patch를 역적용하고 Git 인덱스를 건드리지 않아야 한다."""
    stage_calls = []
    reversed_patches = []
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: {
            "dry_run": dry_run,
            "applicable": True,
            "applied": not dry_run,
            "paths": ["harness/example.py"],
            "before_sha256": {"harness/example.py": _BEFORE_SHA},
            "after_sha256": {"harness/example.py": _BEFORE_SHA},
            "patch_sha256": hashlib.sha256(_work_order()["patch_text"].encode()).hexdigest(),
        },
    )
    monkeypatch.setattr(
        module,
        "run_pytest_verification",
        lambda paths, title="": {
            "success": False,
            "exit_code": 1,
            "results": [],
            "pretty_output": "failed",
            "raw_stdout": "",
            "raw_stderr": "",
        },
    )
    monkeypatch.setattr(
        module,
        "_reverse_patch",
        lambda text: reversed_patches.append(text),
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda action, paths=None, dry_run=True: stage_calls.append((list(paths or []), dry_run)) or {},
    )
    monkeypatch.setattr(
        module,
        "_write_change_set_evidence",
        lambda *args: "evidence.json",
    )

    result = module.run_change_set(_work_order(confirmed=True), dry_run=False)

    assert result["state"] == "ROLLED_BACK"
    assert reversed_patches == [_work_order()["patch_text"]]
    assert stage_calls == []


def test_public_mcp_tool_routes_json_to_change_set_graph(monkeypatch):
    """MCP 공개 함수는 JSON 변경 세트를 새 LangGraph에 전달해야 한다."""
    expected = {"state": "PLANNED"}
    monkeypatch.setattr(
        orchestrator_tools,
        "_run_change_set",
        lambda payload, dry_run: expected,
    )

    result = asyncio.run(
        orchestrator_tools.run_sps_orchestrator(
            json.dumps(_work_order()),
            dry_run=True,
        )
    )

    assert result is expected


def test_patch_execution_does_not_require_separate_write_approval(monkeypatch):
    """source_patch는 dry-run 통과 후 별도 source_write 승인 없이 진행해야 한다."""
    patch_calls = []
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(
        module,
        "source_patch",
        lambda patch_text, dry_run=True: patch_calls.append(dry_run)
        or _patch_receipt(dry_run),
    )
    monkeypatch.setattr(
        module,
        "run_pytest_verification",
        lambda paths, title="": {"success": True, "exit_code": 0, "results": []},
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda action, paths=None, dry_run=True: {"staged_paths": list(paths or [])},
    )
    monkeypatch.setattr(module, "_write_change_set_evidence", lambda *args: "evidence.json")

    result = module.run_change_set(_work_order(confirmed=False), dry_run=False)

    assert result["state"] == "STAGED"
    assert patch_calls == [True, False]


def test_source_write_requires_explicit_approval_before_mutation(monkeypatch):
    """source_write 요청은 승인 값이 없으면 어떤 파일도 쓰지 않아야 한다."""
    work_order = _work_order()
    work_order["writes"] = [
        {"path": "harness/new_agent.py", "content": "VALUE = 1\n", "overwrite": False}
    ]
    work_order["stage_groups"]["source"].append("harness/new_agent.py")
    write_calls = []
    monkeypatch.setattr(
        module,
        "source_write",
        lambda **kwargs: write_calls.append(kwargs),
        raising=False,
    )

    with pytest.raises(ValueError, match="source_write_confirmed=true"):
        module.run_change_set(work_order, dry_run=False)

    assert write_calls == []


def test_approved_source_write_runs_before_tests_and_git_add(monkeypatch):
    """승인된 source_write는 파일 저장 후 pytest와 자동 git add로 이어져야 한다."""
    work_order = _work_order()
    work_order["patch_text"] = ""
    work_order["source_write_confirmed"] = True
    work_order["writes"] = [
        {"path": "harness/new_agent.py", "content": "VALUE = 1\n", "overwrite": False}
    ]
    work_order["stage_groups"]["source"] = ["harness/new_agent.py"]
    write_calls = []
    stage_calls = []
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(
        module,
        "source_write",
        lambda **kwargs: write_calls.append(kwargs) or {"path": kwargs["path"], "sha256": "written"},
    )
    monkeypatch.setattr(
        module,
        "run_pytest_verification",
        lambda paths, title="": {"success": True, "exit_code": 0, "results": []},
    )
    monkeypatch.setattr(
        module,
        "git_stage_manage",
        lambda action, paths=None, dry_run=True: stage_calls.append((list(paths or []), dry_run))
        or {"staged_paths": list(paths or [])},
    )
    monkeypatch.setattr(module, "_write_change_set_evidence", lambda *args: "evidence.json")

    result = module.run_change_set(work_order, dry_run=False)

    assert result["state"] == "STAGED"
    assert [call["path"] for call in write_calls] == ["harness/new_agent.py"]
    assert stage_calls == [(["harness/new_agent.py"], True), (["harness/new_agent.py"], False)]


def test_commit_waits_for_approval_after_source_staging(monkeypatch):
    """commit 요청이 미승인이면 source는 staged 상태로 남고 commit은 실행하지 않는다."""
    work_order = _work_order(confirmed=True)
    work_order["commit"] = {
        "requested": True,
        "confirmed": False,
        "message": "feat: apply SPS change set",
    }
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(module, "source_patch", lambda text, dry_run=True: _patch_receipt(dry_run))
    monkeypatch.setattr(module, "run_pytest_verification", lambda paths, title="": {"success": True})
    monkeypatch.setattr(module, "git_stage_manage", lambda action, paths=None, dry_run=True: {"staged_paths": list(paths or [])})
    monkeypatch.setattr(module, "_write_change_set_evidence", lambda *args: "evidence.json")
    commit_calls = []
    monkeypatch.setattr(module, "git_commit", lambda **kwargs: commit_calls.append(kwargs), raising=False)

    result = module.run_change_set(work_order, dry_run=False)

    assert result["commit_state"] == "AWAITING_APPROVAL"
    assert commit_calls == []


def test_confirmed_commit_runs_dry_run_then_commit(monkeypatch):
    """승인된 commit만 정확한 staged 경로로 dry-run 후 실행해야 한다."""
    work_order = _work_order(confirmed=True)
    work_order["commit"] = {"requested": True, "confirmed": True, "message": "feat: SPS change set"}
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(module, "source_patch", lambda text, dry_run=True: _patch_receipt(dry_run))
    monkeypatch.setattr(module, "run_pytest_verification", lambda paths, title="": {"success": True})
    monkeypatch.setattr(module, "git_stage_manage", lambda action, paths=None, dry_run=True: {"staged_paths": list(paths or [])})
    monkeypatch.setattr(module, "_write_change_set_evidence", lambda *args: "evidence.json")
    commit_calls = []
    monkeypatch.setattr(
        module,
        "git_commit",
        lambda message, expected_paths, dry_run=True: commit_calls.append(dry_run)
        or {"committed": not dry_run},
        raising=False,
    )

    result = module.run_change_set(work_order, dry_run=False)

    assert result["state"] == "COMMITTED"
    assert commit_calls == [True, False]


def test_dry_run_persists_source_hashes_and_patch_plan(monkeypatch, tmp_path):
    """계획만 실행해도 실제로 읽은 원본 해시와 dry-run 증빙이 남아야 한다."""
    import hashlib
    import subprocess
    from harness.mcp.tools import patch_tools

    (tmp_path / "harness").mkdir(exist_ok=True)
    source = tmp_path / "harness/example.py"
    source.write_text("OLD = True\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(patch_tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(module, "git_stage_manage", lambda *args, **kwargs: {})
    result = module.run_change_set(_work_order(), dry_run=True)

    report = json.loads((tmp_path / result["evidence_path"]).read_text())
    expected = hashlib.sha256(source.read_bytes()).hexdigest()
    assert report["source_before_sha256"] == {"harness/example.py": expected}
    assert report["patch_plan"]["dry_run"] is True
    assert report["state"] == "PLANNED"
    assert source.read_text() == "OLD = True\n"


def test_source_change_after_check_blocks_apply(monkeypatch, tmp_path):
    """dry-run 이후 원본이 바뀌면 실제 patch·pytest·staging 전에 중단해야 한다."""
    from harness.mcp.tools import patch_tools

    (tmp_path / "harness").mkdir(exist_ok=True)
    source = tmp_path / "harness/example.py"
    source.write_text("OLD = True\n", encoding="utf-8")
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(patch_tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    plan = module._validate_request(_work_order(), False)
    plan["patch_plan"] = {
        "dry_run": True, "applicable": True, "paths": ["harness/example.py"],
        "before_sha256": {"harness/example.py": "0" * 64},
    }
    plan["source_before_sha256"] = {"harness/example.py": "0" * 64}
    calls = []
    monkeypatch.setattr(module, "source_patch", lambda *a, **k: calls.append(k))
    with pytest.raises(ValueError, match="source changed since dry-run"):
        module._apply_patch_node(plan)
    assert calls == []
    assert source.read_text() == "OLD = True\n"


def test_missing_patch_hash_evidence_is_rejected(monkeypatch):
    """해시가 없는 잘못된 dry-run 응답은 성공 계획으로 인정하지 않아야 한다."""
    monkeypatch.setattr(module, "source_patch", lambda *a, **k: {
        "dry_run": True, "applicable": True, "paths": ["harness/example.py"],
    })
    with pytest.raises(ValueError, match="patch hash evidence"):
        module.run_change_set(_work_order(), dry_run=True)


def test_real_apply_receipt_exists_before_pytest(monkeypatch, tmp_path):
    """실제 Git patch의 전후 해시가 pytest 실행 전에 디스크 증빙에 남아야 한다."""
    import subprocess
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(module, "_staged_paths", lambda: [])
    monkeypatch.setattr(module, "git_stage_manage", lambda *a, **k: {})
    observed = []

    def verify_receipt(paths, title=""):
        report = json.loads((tmp_path / "harness/memory/orchestrator_runs/change-set-change-001.json").read_text())
        assert report["state"] == "APPLIED"
        assert report["patch_plan"]["dry_run"] is True
        assert report["patch_result"]["applied"] is True
        assert report["source_before_sha256"]["harness/example.py"] == _BEFORE_SHA
        after = hashlib.sha256((tmp_path / "harness/example.py").read_bytes()).hexdigest()
        assert report["source_after_sha256"]["harness/example.py"] == after
        assert after != _BEFORE_SHA
        observed.append(True)
        return {"success": True}

    monkeypatch.setattr(module, "run_pytest_verification", verify_receipt)
    result = module.run_change_set(_work_order(), dry_run=False)
    assert result["state"] == "STAGED"
    assert observed == [True]


def test_evidence_save_failure_prevents_source_mutation(monkeypatch):
    """증빙을 저장하지 못하면 검사만 끝내고 실제 patch·pytest·Git 변경을 금지한다."""
    calls = []
    monkeypatch.setattr(module, "source_patch", lambda text, dry_run=True: calls.append(dry_run) or _patch_receipt(dry_run))

    def fail_save(*args):
        raise OSError("evidence disk unavailable")

    monkeypatch.setattr(module, "_write_change_set_evidence", fail_save)
    with pytest.raises(OSError, match="evidence disk unavailable"):
        module.run_change_set(_work_order(), dry_run=False)
    assert calls == [True]



def test_real_patch_changes_source_then_stages_after_pytest(monkeypatch, tmp_path):
    """실제 patch 적용과 실제 Git index 변경이 pytest 뒤에 오는지 임시 저장소로 검증한다."""
    import subprocess
    from harness.mcp.tools import git_mutation_tools, patch_tools

    # 현재 작업 저장소를 건드리지 않도록 모든 실변경을 pytest 임시 저장소로 격리한다.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(patch_tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(git_mutation_tools, "PROJECT_ROOT", tmp_path)
    source = tmp_path / "harness/example.py"
    events = []

    real_patch = module.source_patch
    def apply_patch(patch_text, dry_run=True):
        result = real_patch(patch_text, dry_run=dry_run)
        events.append(("source_patch", dry_run))
        return result

    real_git_stage = module.git_stage_manage
    def stage(action, paths=None, dry_run=True):
        # git add 요청은 실제 파일 적용과 pytest 성공 이후에만 허용한다.
        assert "pytest" in events
        assert source.read_text(encoding="utf-8") == "OLD = False\n"
        events.append(("git_add", dry_run))
        return real_git_stage(action=action, paths=paths, dry_run=dry_run)

    def verify(paths, title=""):
        assert source.read_text(encoding="utf-8") == "OLD = False\n"
        cached = subprocess.run(
            ["git", "-C", str(tmp_path), "diff", "--cached", "--name-only"],
            check=True, capture_output=True, text=True,
        ).stdout.splitlines()
        assert cached == []
        events.append("pytest")
        return {"success": True, "exit_code": 0, "results": []}

    monkeypatch.setattr(module, "source_patch", apply_patch)
    monkeypatch.setattr(module, "git_stage_manage", stage)
    monkeypatch.setattr(module, "run_pytest_verification", verify)

    result = module.run_change_set(_work_order(), dry_run=False)

    assert result["state"] == "STAGED"
    assert source.read_text(encoding="utf-8") == "OLD = False\n"
    assert events == [
        ("source_patch", True), ("source_patch", False), "pytest",
        ("git_add", True), ("git_add", False),
    ]
    cached = subprocess.run(
        ["git", "-C", str(tmp_path), "diff", "--cached", "--name-only"],
        check=True, capture_output=True, text=True,
    ).stdout.splitlines()
    assert cached == ["harness/example.py"]


def test_real_source_write_changes_file_then_stages_after_pytest(monkeypatch, tmp_path):
    """실제 승인 write와 실제 Git index 변경도 pytest 뒤 순서인지 임시 저장소로 검증한다."""
    import subprocess
    from harness.mcp.tools import git_mutation_tools, write_tools

    # 새 파일·Git index는 tmp_path에만 생성해 실제 프로젝트 인덱스를 보호한다.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(write_tools, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(git_mutation_tools, "PROJECT_ROOT", tmp_path)
    path = "harness/new_agent.py"
    target = tmp_path / path
    events = []
    work_order = _work_order()
    work_order["patch_text"] = ""
    work_order["source_write_confirmed"] = True
    work_order["writes"] = [
        {"path": path, "content": "VALUE = 2\n", "overwrite": False, "create_parent": True}
    ]
    work_order["stage_groups"]["source"] = [path]

    real_write = module.source_write
    def write_source(**kwargs):
        result = real_write(**kwargs)
        events.append(("source_write", kwargs["path"]))
        return result

    real_git_stage = module.git_stage_manage
    def stage(action, paths=None, dry_run=True):
        # 실제 index 변경은 source_write와 pytest 확인이 끝난 뒤에만 수행한다.
        assert "pytest" in events
        assert target.read_text(encoding="utf-8") == "VALUE = 2\n"
        events.append(("git_add", dry_run))
        return real_git_stage(action=action, paths=paths, dry_run=dry_run)

    def verify(paths, title=""):
        assert target.read_text(encoding="utf-8") == "VALUE = 2\n"
        cached = subprocess.run(
            ["git", "-C", str(tmp_path), "diff", "--cached", "--name-only"],
            check=True, capture_output=True, text=True,
        ).stdout.splitlines()
        assert cached == []
        events.append("pytest")
        return {"success": True, "exit_code": 0, "results": []}

    monkeypatch.setattr(module, "source_write", write_source)
    monkeypatch.setattr(module, "git_stage_manage", stage)
    monkeypatch.setattr(module, "run_pytest_verification", verify)

    result = module.run_change_set(work_order, dry_run=False)

    assert result["state"] == "STAGED"
    assert target.read_text(encoding="utf-8") == "VALUE = 2\n"
    assert events == [
        ("source_write", path), "pytest", ("git_add", True), ("git_add", False),
    ]
    cached = subprocess.run(
        ["git", "-C", str(tmp_path), "diff", "--cached", "--name-only"],
        check=True, capture_output=True, text=True,
    ).stdout.splitlines()
    assert cached == [path]
