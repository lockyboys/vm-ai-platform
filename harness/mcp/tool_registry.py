# =============================================================================
# File Name   : harness/mcp/tool_registry.py
# Purpose     : SPS Harness 59개 MCP 도구의 프로파일(dev/db/ops/all) 분류 및 보안·감사 래핑 등록기
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261211 | Gemini | 58개 도구를 sps-dev(29), sps-db(26), sps-ops(3)로 분리하고 등록 시 자동 래핑 적용
# =============================================================================

from __future__ import annotations

from typing import Any, Callable, Literal

from mcp.server.fastmcp import FastMCP

from harness.mcp.agents.self_repair_engine import self_repair_run, self_repair_target_register
from harness.mcp.scope_guard import ADMIN_TOOL_NAMES, admin_scope_required
from harness.mcp.source_audit import SOURCE_AUDIT_TASK_TYPES, source_audit_recorded
from harness.mcp.tools.agent_memory_tools import agent_long_term_memory_save
from harness.mcp.tools.apply_proposal_tools import apply_source_proposal
from harness.mcp.tools.backup_tools import (
    database_backup_create,
    database_backup_verify,
    mongodb_backup_collection,
    mongodb_backup_delete,
    mongodb_backup_verify,
)
from harness.mcp.tools.blind_review_jobs_v2 import (
    status as blind_review_status,
    submit as submit_blind_review,
)
from harness.mcp.tools.crawler_probe_tools import crawler_probe
from haness.video_agent.request import analyze_audio, batch as analyze_youtube_batch
from harness.mcp.tools.execution_link_document_tools import mongodb_repair_execution_link_ids
from harness.mcp.tools.execution_tools import mcp_codex_apps_run_python_source
from harness.mcp.tools.git_mutation_tools import git_commit, git_stage_manage
from harness.mcp.tools.git_tools import git_blame, git_diff, git_log, git_status
from harness.mcp.tools.harness_memory_tools import (
    get_current_checkpoint,
    get_harness_instructions,
    list_harness_memory,
    read_harness_memory,
    update_current_checkpoint,
)
from harness.mcp.tools.identifier_tools import identifier_generate
from harness.mcp.tools.model_history_audit_ddl_tool import mariadb_ddl_execute
from harness.mcp.tools.mongodb_delete_tool import mongodb_delete_document
from harness.mcp.tools.mongodb_tools import (
    mongodb_collection_stats,
    mongodb_create_collection,
    mongodb_documents,
    mongodb_list_collections,
    mongodb_rename_collection,
    mongodb_save_document,
    mongodb_update_document,
    verified_sql,
)
from harness.mcp.tools.multi_persona_tools import review_python_source
from harness.mcp.tools.object_lifecycle_tools import object_lifecycle_reconcile
from harness.mcp.tools.operational_tools import operational_service_diagnostics
from harness.mcp.tools.orchestrator_tools import run_sps_orchestrator
from harness.mcp.tools.patch_tools import source_delete, source_patch, source_rename
from harness.mcp.tools.pytest_jobs import (
    status as pytest_job_status,
    submit as submit_pytest_job,
)
from harness.mcp.tools.pytest_tools import run_pytest_verification
from harness.mcp.tools.repository_table_object_tools import repository_table_object_reconcile
from harness.mcp.tools.repository_tools import (
    repository_foreign_keys,
    repository_inventory,
    repository_logical_relations,
    table_data,
    table_schema,
)
from harness.mcp.tools.source_edit_guard import status as source_edit_guard_status
from harness.mcp.tools.source_tools import source_read, source_search
from harness.mcp.tools.verified_sql_tools import verified_sql_execute, verified_sql_register
from harness.mcp.tools.write_tools import source_write

ProfileName = Literal["dev", "db", "ops", "all"]
ToolSpec = tuple[str, Callable[..., Any]]

DEV_TOOL_SPECS: tuple[ToolSpec, ...] = (
    # Harness 지침·체크포인트·메모리 (5)
    ("get_harness_instructions", get_harness_instructions),
    ("get_current_checkpoint", get_current_checkpoint),
    ("update_current_checkpoint", update_current_checkpoint),
    ("list_harness_memory", list_harness_memory),
    ("read_harness_memory", read_harness_memory),
    # 소스 조회·편집 (6)
    ("source_search", source_search),
    ("source_read", source_read),
    ("source_write", source_write),
    ("source_patch", source_patch),
    ("source_delete", source_delete),
    ("source_rename", source_rename),
    # 테스트 (3)
    ("run_pytest_verification", run_pytest_verification),
    ("submit_pytest_job", submit_pytest_job),
    ("pytest_job_status", pytest_job_status),
    # 리뷰·자기수리·오케스트레이터·실행 (9)
    ("submit_blind_review", submit_blind_review),
    ("blind_review_status", blind_review_status),
    ("source_edit_guard_status", source_edit_guard_status),
    ("review_python_source", review_python_source),
    ("apply_source_proposal", apply_source_proposal),
    ("self_repair_target_register", self_repair_target_register),
    ("self_repair_run", self_repair_run),
    ("run_sps_orchestrator", run_sps_orchestrator),
    ("mcp_codex_apps_run_python_source", mcp_codex_apps_run_python_source),
    # Git 조회·스테이징·커밋 (6)
    ("git_status", git_status),
    ("git_diff", git_diff),
    ("git_log", git_log),
    ("git_blame", git_blame),
    ("git_stage_manage", git_stage_manage),
    ("git_commit", git_commit),
)

DB_TOOL_SPECS: tuple[ToolSpec, ...] = (
    # Repository 메타·테이블 조회 (5)
    ("table_schema", table_schema),
    ("table_data", table_data),
    ("repository_inventory", repository_inventory),
    ("repository_foreign_keys", repository_foreign_keys),
    ("repository_logical_relations", repository_logical_relations),
    # Verified SQL·DDL (4)
    ("verified_sql", verified_sql),
    ("verified_sql_register", verified_sql_register),
    ("verified_sql_execute", verified_sql_execute),
    ("mariadb_ddl_execute", mariadb_ddl_execute),
    # ID·객체 정합 (3)
    ("identifier_generate", identifier_generate),
    ("object_lifecycle_reconcile", object_lifecycle_reconcile),
    ("repository_table_object_reconcile", repository_table_object_reconcile),
    # MongoDB (9)
    ("mongodb_list_collections", mongodb_list_collections),
    ("mongodb_create_collection", mongodb_create_collection),
    ("mongodb_collection_stats", mongodb_collection_stats),
    ("mongodb_documents", mongodb_documents),
    ("mongodb_rename_collection", mongodb_rename_collection),
    ("mongodb_save_document", mongodb_save_document),
    ("mongodb_update_document", mongodb_update_document),
    ("mongodb_repair_execution_link_ids", mongodb_repair_execution_link_ids),
    ("mongodb_delete_document", mongodb_delete_document),
    # 백업·검증·삭제 (5)
    ("database_backup_create", database_backup_create),
    ("database_backup_verify", database_backup_verify),
    ("mongodb_backup_collection", mongodb_backup_collection),
    ("mongodb_backup_verify", mongodb_backup_verify),
    ("mongodb_backup_delete", mongodb_backup_delete),
)

OPS_TOOL_SPECS: tuple[ToolSpec, ...] = (
    # 운영 진단·패시브 크롤러·에이전트 장기 메모리·영상 및 음성 분석 (5)
    ("operational_service_diagnostics", operational_service_diagnostics),
    ("crawler_probe", crawler_probe),
    ("analyze_youtube_batch", analyze_youtube_batch),
    ("analyze_audio", analyze_audio),
    ("agent_long_term_memory_save", agent_long_term_memory_save),
)

PROFILE_TOOL_SPECS: dict[str, tuple[ToolSpec, ...]] = {
    "dev": DEV_TOOL_SPECS,
    "db": DB_TOOL_SPECS,
    "ops": OPS_TOOL_SPECS,
    "all": DEV_TOOL_SPECS + DB_TOOL_SPECS + OPS_TOOL_SPECS,
}


def _validate_registry_integrity() -> None:
    """기동 시점에 프로파일 간 중복·누락과 가드/감사 대상 포함 여부를 검증한다."""
    dev_names = {name for name, _ in DEV_TOOL_SPECS}
    db_names = {name for name, _ in DB_TOOL_SPECS}
    ops_names = {name for name, _ in OPS_TOOL_SPECS}

    if len(dev_names) != len(DEV_TOOL_SPECS):
        raise RuntimeError("Duplicate tool name detected in DEV_TOOL_SPECS.")
    if len(db_names) != len(DB_TOOL_SPECS):
        raise RuntimeError("Duplicate tool name detected in DB_TOOL_SPECS.")
    if len(ops_names) != len(OPS_TOOL_SPECS):
        raise RuntimeError("Duplicate tool name detected in OPS_TOOL_SPECS.")

    overlap = (dev_names & db_names) | (db_names & ops_names) | (dev_names & ops_names)
    if overlap:
        raise RuntimeError(f"Tool overlap across server profiles: {sorted(overlap)}")

    all_names = dev_names | db_names | ops_names
    missing_admin = ADMIN_TOOL_NAMES - all_names
    if missing_admin:
        raise RuntimeError(f"ADMIN_TOOL_NAMES missing from tool registry: {sorted(missing_admin)}")

    missing_audit = set(SOURCE_AUDIT_TASK_TYPES) - all_names
    if missing_audit:
        raise RuntimeError(f"SOURCE_AUDIT_TASK_TYPES missing from tool registry: {sorted(missing_audit)}")


_validate_registry_integrity()


def wrap_tool_for_registration(tool_name: str, func: Callable[..., Any]) -> Callable[..., Any]:
    """등록 전 감사 래퍼와 관리자 scope 가드를 순서대로 적용한다.

    admin_scope_required를 바깥쪽에 두어 권한이 없는 호출은 감사 기록 전에 즉시 차단된다.
    """
    wrapped = func
    if tool_name in SOURCE_AUDIT_TASK_TYPES:
        wrapped = source_audit_recorded(wrapped)
        setattr(wrapped, "_sps_source_audit_wrapped", True)
    if tool_name in ADMIN_TOOL_NAMES:
        wrapped = admin_scope_required(wrapped)
        setattr(wrapped, "_sps_admin_scope_wrapped", True)
    return wrapped


def register_profile_tools(server: FastMCP, profile: ProfileName) -> list[str]:
    """지정된 프로파일(dev/db/ops/all)의 모든 도구를 래핑 후 FastMCP에 등록한다."""
    if profile not in PROFILE_TOOL_SPECS:
        raise ValueError(f"Unknown MCP server profile: {profile!r}")

    registered: list[str] = []
    for tool_name, func in PROFILE_TOOL_SPECS[profile]:
        wrapped = wrap_tool_for_registration(tool_name, func)
        server.tool(name=tool_name)(wrapped)
        registered.append(tool_name)
    return registered
