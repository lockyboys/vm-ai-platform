# =============================================================================
# File Name   : harness/mcp/tools/edit_growth_memory.py
# Purpose     : 소스 수정 회고(잘된 점·잘못한 점·교훈) 영구 저장, 사전 회상(Recall),
#               반복 실수 학습 및 성장 이력 관리 모듈
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261211 | Gemini | 수정이력 절대 미삭제·잘된점/잘못한점 회고·재발방지 학습 루프 신설
# =============================================================================
"""소스 수정이력을 버리지 않고 잘된 점·잘못한 점·교훈을 누적 저장 및 회상하는 모듈.

설계 원칙:
- 이력 불변(Append-Only): 과거 회고·실수·교훈 문서는 절대 삭제하지 않고 누적한다.
- 이중 기록(MongoDB + 로컬 JSONL 내구성 폴백): MongoDB 저장이 일시 실패하더라도
  로컬 JSONL 원장(harness/memory/edit_retrospectives.jsonl)에 남겨 기억 유실을 막는다.
- 수정 전 회상(Recall): 대상 파일·모듈의 과거 실수(went_wrong), 성공 패턴(went_well),
  교훈(learned_rules), 반복 실수(recurrence_count >= 2) 규칙을 꺼내 보여 준다.
- 가드 연계(Growth Guard): 같은 실수 패턴이 2회 이상 누적되면 경고/사전 체크리스트를 생성한다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from common.common_function import normalize_required_text

LOGGER = logging.getLogger(__name__)

PROJECT_ROOT = Path("/data/vm_project")
MEMORY_DIR = PROJECT_ROOT / "harness" / "memory"
FALLBACK_JSONL_PATH = MEMORY_DIR / "edit_retrospectives.jsonl"

DEFAULT_COLLECTION_NAME = "source_edit_retrospectives"
DEFAULT_DATABASE_ROLE = "STORY"

_KST = timezone(timedelta(hours=9))
_VALID_OUTCOMES = frozenset({"SUCCESS", "FAILED", "ROLLED_BACK", "PARTIAL"})
_VALID_TASK_TYPES = frozenset(
    {
        "SOURCE_PATCH",
        "SOURCE_WRITE",
        "SOURCE_DELETE",
        "SOURCE_RENAME",
        "APPLY_PROPOSAL",
        "SELF_REPAIR",
        "MANUAL_RETROSPECTIVE",
    }
)


def _now_kst_iso() -> str:
    return datetime.now(_KST).isoformat(timespec="seconds")


def _normalize_str_list(values: list[str] | tuple[str, ...] | str | None) -> list[str]:
    if values is None:
        return []
    if isinstance(values, str):
        stripped = values.strip()
        return [stripped] if stripped else []
    items: list[str] = []
    for item in values:
        text = str(item or "").strip()
        if text and text not in items:
            items.append(text)
    return items


def _pattern_fingerprint(file_path: str, tags: list[str], went_wrong: list[str], root_cause: str) -> str:
    """실수 패턴을 묶어 재발 횟수(recurrence_count)를 집계하기 위한 지문을 생성한다."""
    top_dir = "/".join(Path(file_path).parts[:2]) if Path(file_path).parts else file_path
    normalized_tags = sorted(t.lower() for t in tags)
    basis = json.dumps(
        {
            "scope": top_dir,
            "tags": normalized_tags,
            "root_cause_head": root_cause.strip().lower()[:80],
            "went_wrong_head": [w.strip().lower()[:80] for w in went_wrong[:2]],
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:16]


def _mongo_collection():
    """기존 프로젝트 설정(MONGO_URI / MONGODB_URI / config)으로 MongoDB 컬렉션을 연다."""
    try:
        from pymongo import MongoClient
    except ImportError:
        return None

    uri = (
        os.getenv("MONGO_URI")
        or os.getenv("MONGODB_URI")
        or ""
    ).strip()
    db_name = os.getenv("MONGODB_DB_NAME", "").strip()

    if not uri:
        try:
            import config as project_config

            uri = str(
                getattr(project_config, "MONGO_URI", "")
                or getattr(project_config, "MONGODB_URI", "")
                or ""
            ).strip()
            if not db_name:
                db_name = str(
                    getattr(project_config, "MONGODB_DB_NAME", "")
                    or getattr(project_config, "STORY_DB_NAME", "")
                    or DEFAULT_DATABASE_ROLE
                ).strip()
        except Exception:  # noqa: BLE001
            pass

    if not uri:
        return None

    client = MongoClient(uri, serverSelectionTimeoutMS=2000)
    db = client[db_name or DEFAULT_DATABASE_ROLE]
    return db[DEFAULT_COLLECTION_NAME]


def _append_fallback_jsonl(doc: dict[str, Any]) -> str:
    """이력 유실 방지를 위해 로컬 append-only JSONL 파일에도 동일 회고를 남긴다."""
    FALLBACK_JSONL_PATH.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(doc, ensure_ascii=False)
    with FALLBACK_JSONL_PATH.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    try:
        return str(FALLBACK_JSONL_PATH.resolve().relative_to(PROJECT_ROOT.resolve()))
    except ValueError:
        return str(FALLBACK_JSONL_PATH)


def _read_fallback_jsonl() -> list[dict[str, Any]]:
    if not FALLBACK_JSONL_PATH.exists():
        return []
    rows: list[dict[str, Any]] = []
    for raw_line in FALLBACK_JSONL_PATH.read_text(encoding="utf-8").splitlines():
        text = raw_line.strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                rows.append(parsed)
        except json.JSONDecodeError:
            LOGGER.warning("손상된 회고 JSONL 라인 건너뜀(이력 보존): %s", text[:80])
    return rows


def _load_all_records() -> tuple[list[dict[str, Any]], str]:
    """MongoDB와 로컬 원장을 합쳐 누락 없는 전체 이력을 반환한다(삭제 없이 병합)."""
    merged_by_id: dict[str, dict[str, Any]] = {}
    sources: list[str] = []

    for row in _read_fallback_jsonl():
        rid = str(row.get("retrospective_id") or uuid4().hex)
        merged_by_id[rid] = row
    if merged_by_id:
        sources.append("jsonl_fallback")

    col = _mongo_collection()
    if col is not None:
        try:
            cursor = col.find({}, {"_id": 0}).sort("created_at_kst", -1).limit(500)
            for doc in cursor:
                if not isinstance(doc, dict):
                    continue
                rid = str(doc.get("retrospective_id") or uuid4().hex)
                if rid not in merged_by_id:
                    merged_by_id[rid] = doc
                else:
                    # 회고 내용이 더 풍부한 쪽을 우선 유지
                    existing = merged_by_id[rid]
                    if len(json.dumps(doc, default=str)) >= len(json.dumps(existing, default=str)):
                        merged_by_id[rid] = doc
            sources.append("mongodb")
        except Exception:  # noqa: BLE001
            LOGGER.warning("MongoDB 회고 조회 실패 — 로컬 이력 원장으로 계속 진행", exc_info=True)

    records = sorted(
        merged_by_id.values(),
        key=lambda item: str(item.get("created_at_kst") or ""),
        reverse=True,
    )
    source_label = "+".join(sources) if sources else "empty"
    return records, source_label


def save_edit_retrospective(
    file_path: str,
    task_type: str = "SOURCE_PATCH",
    outcome: str = "SUCCESS",
    went_well: list[str] | tuple[str, ...] | str | None = None,
    went_wrong: list[str] | tuple[str, ...] | str | None = None,
    root_cause: str = "",
    learned_rules: list[str] | tuple[str, ...] | str | None = None,
    tags: list[str] | tuple[str, ...] | str | None = None,
    audit_id: str | None = None,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """소스 수정 후 잘된 점·잘못한 점·교훈을 MongoDB(및 로컬 원장)에 영구 저장한다."""
    norm_file = normalize_required_text(file_path, "file_path")
    norm_task = str(task_type or "SOURCE_PATCH").strip().upper()
    if norm_task not in _VALID_TASK_TYPES:
        raise ValueError(f"Unsupported task_type: {task_type!r}")

    norm_outcome = str(outcome or "SUCCESS").strip().upper()
    if norm_outcome not in _VALID_OUTCOMES:
        raise ValueError(f"Unsupported outcome: {outcome!r}")

    well_list = _normalize_str_list(went_well)
    wrong_list = _normalize_str_list(went_wrong)
    rules_list = _normalize_str_list(learned_rules)
    tag_list = _normalize_str_list(tags)
    cause_text = str(root_cause or "").strip()

    # 잘못된 점이나 원인이 있는데 규칙이 비어 있으면 최소 1개 재발 방지 규칙을 자동 생성
    if (wrong_list or cause_text or norm_outcome in {"FAILED", "ROLLED_BACK"}) and not rules_list:
        fallback_rule = cause_text or (wrong_list[0] if wrong_list else f"{norm_file} 수정 전 테스트·전후 해시 확인")
        rules_list.append(f"[{norm_file}] 동일 실수 재발 방지: {fallback_rule}")

    # 잘된 점이 비어 있고 성공이면 기본 성공 회고 기록
    if norm_outcome == "SUCCESS" and not well_list:
        well_list.append(f"{norm_file} ({norm_task}) 수정 및 검증 완료")

    fingerprint = _pattern_fingerprint(norm_file, tag_list, wrong_list, cause_text)
    existing_records, _ = _load_all_records()
    prior_same_pattern = [
        r for r in existing_records
        if r.get("pattern_fingerprint") == fingerprint and r.get("went_wrong")
    ]
    recurrence_count = len(prior_same_pattern) + (1 if wrong_list or norm_outcome in {"FAILED", "ROLLED_BACK"} else 0)
    evolved_to_guard_rule = recurrence_count >= 2

    retro_id = f"RETRO_{datetime.now(_KST):%Y%m%d_%H%M%S}_{uuid4().hex[:8]}"
    created_at = _now_kst_iso()

    document: dict[str, Any] = {
        "retrospective_id": retro_id,
        "audit_id": str(audit_id).strip() if audit_id else None,
        "file_path": norm_file,
        "module_prefix": "/".join(Path(norm_file).parts[:2]) if Path(norm_file).parts else norm_file,
        "task_type": norm_task,
        "outcome": norm_outcome,
        "went_well": well_list,
        "went_wrong": wrong_list,
        "root_cause": cause_text,
        "learned_rules": rules_list,
        "tags": tag_list,
        "pattern_fingerprint": fingerprint,
        "recurrence_count": recurrence_count,
        "evolved_to_guard_rule": evolved_to_guard_rule,
        "metrics": dict(metrics or {}),
        "created_at_kst": created_at,
    }

    fallback_rel_path = _append_fallback_jsonl(document)
    saved_to_mongo = False
    mongo_error: str | None = None

    col = _mongo_collection()
    if col is not None:
        try:
            col.insert_one(dict(document))
            saved_to_mongo = True
        except Exception as exc:  # noqa: BLE001
            mongo_error = str(exc)
            LOGGER.warning("MongoDB 회고 저장 실패 — 로컬 원장에는 보관됨: %s", exc)
    else:
        mongo_error = "MongoDB client/URI not configured; stored in append-only JSONL ledger."

    return {
        "saved": True,
        "saved_to_mongodb": saved_to_mongo,
        "fallback_path": fallback_rel_path,
        "mongo_note": mongo_error,
        "retrospective_id": retro_id,
        "recurrence_count": recurrence_count,
        "evolved_to_guard_rule": evolved_to_guard_rule,
        "record": document,
    }


def recall_before_edit(
    file_path: str,
    limit: int = 10,
) -> dict[str, Any]:
    """수정 직전에 해당 파일 및 동일 모듈의 과거 실수·잘된 점·교훈을 회상한다."""
    norm_file = normalize_required_text(file_path, "file_path")
    bounded_limit = max(1, min(int(limit), 50))
    records, source = _load_all_records()

    module_prefix = "/".join(Path(norm_file).parts[:2]) if Path(norm_file).parts else norm_file
    exact_matches = [r for r in records if r.get("file_path") == norm_file]
    module_matches = [
        r for r in records
        if r.get("file_path") != norm_file and r.get("module_prefix") == module_prefix
    ]
    ranked = exact_matches + module_matches

    mistakes: list[dict[str, Any]] = []
    strengths: list[str] = []
    rules: list[str] = []
    guard_warnings: list[str] = []

    for rec in ranked:
        for item in rec.get("went_wrong") or []:
            mistakes.append(
                {
                    "retrospective_id": rec.get("retrospective_id"),
                    "file_path": rec.get("file_path"),
                    "outcome": rec.get("outcome"),
                    "went_wrong": item,
                    "root_cause": rec.get("root_cause", ""),
                    "recurrence_count": rec.get("recurrence_count", 1),
                    "created_at_kst": rec.get("created_at_kst"),
                }
            )
        for well in rec.get("went_well") or []:
            if well not in strengths:
                strengths.append(well)
        for rule in rec.get("learned_rules") or []:
            if rule not in rules:
                rules.append(rule)
        if rec.get("evolved_to_guard_rule"):
            warn_msg = (
                f"[반복 실수 주의 x{rec.get('recurrence_count', 2)}] "
                f"{rec.get('file_path')}: {rec.get('root_cause') or '; '.join(rec.get('went_wrong') or [])}"
            )
            if warn_msg not in guard_warnings:
                guard_warnings.append(warn_msg)

    return {
        "file_path": norm_file,
        "storage_source": source,
        "exact_file_history_count": len(exact_matches),
        "module_history_count": len(module_matches),
        "past_mistakes": mistakes[:bounded_limit],
        "past_strengths": strengths[:bounded_limit],
        "learned_rules": rules[:bounded_limit],
        "evolved_guard_warnings": guard_warnings,
        "recent_records": ranked[:bounded_limit],
    }


def growth_summary(limit: int = 20) -> dict[str, Any]:
    """누적된 전체 수정 회고에서 성공/실패/롤백 추이와 진화한 규칙 현황을 집계한다."""
    bounded_limit = max(1, min(int(limit), 100))
    records, source = _load_all_records()

    outcome_counts: dict[str, int] = {"SUCCESS": 0, "FAILED": 0, "ROLLED_BACK": 0, "PARTIAL": 0}
    evolved_rules: list[dict[str, Any]] = []
    all_rules: list[str] = []

    for rec in records:
        out = str(rec.get("outcome") or "SUCCESS").upper()
        outcome_counts[out] = outcome_counts.get(out, 0) + 1
        for rule in rec.get("learned_rules") or []:
            if rule not in all_rules:
                all_rules.append(rule)
        if rec.get("evolved_to_guard_rule"):
            evolved_rules.append(
                {
                    "retrospective_id": rec.get("retrospective_id"),
                    "file_path": rec.get("file_path"),
                    "recurrence_count": rec.get("recurrence_count", 2),
                    "root_cause": rec.get("root_cause", ""),
                    "learned_rules": rec.get("learned_rules", []),
                }
            )

    return {
        "storage_source": source,
        "total_retrospectives": len(records),
        "outcome_breakdown": outcome_counts,
        "total_learned_rules": len(all_rules),
        "evolved_guard_rules_count": len(evolved_rules),
        "evolved_guard_rules": evolved_rules[:bounded_limit],
        "latest_learned_rules": all_rules[:bounded_limit],
        "recent_retrospectives": records[:bounded_limit],
    }


def record_automatic_edit_outcome(
    tool_name: str,
    file_paths: list[str],
    result: Any,
    *,
    audit_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """source_patch / source_write / apply_source_proposal 실행 결과에서 회고를 자동 생성해 저장한다."""
    created: list[dict[str, Any]] = []
    ids = list(audit_ids or [])

    for idx, raw_path in enumerate(file_paths):
        f_path = str(raw_path or "").strip()
        if not f_path:
            continue
        aid = ids[idx] if idx < len(ids) else None

        rolled_back = bool(isinstance(result, dict) and result.get("rolled_back"))
        partial = bool(isinstance(result, dict) and result.get("partial"))
        applied = bool(isinstance(result, dict) and result.get("applied"))

        if rolled_back:
            outcome = "ROLLED_BACK"
            reason = str((result or {}).get("reason") or "검증 실패로 원본 자동 복원됨")
            went_well = ["변경 전 백업 및 자동 롤백으로 원본 손상 방지"]
            went_wrong = [f"{tool_name} 적용 후 검증 실패({reason})"]
            rules = [f"[{f_path}] 롤백 원인({reason}) 해소 전 동일 방식 재적용 금지"]
            tags = ["auto_rollback", tool_name.lower()]
        elif partial:
            outcome = "PARTIAL"
            reverted_defs = (result or {}).get("reverted_functions") or []
            went_well = ["기준선 테스트 퇴행 없이 일부 개선 반영"]
            went_wrong = [f"일부 함수 퇴행 발생 → 자동 원복({', '.join(reverted_defs) or '항목 확인'})"]
            rules = [f"[{f_path}] 결함 무관 함수 수정 자제 및 타겟 함수 한정 패치"]
            tags = ["partial_apply", tool_name.lower()]
        else:
            outcome = "SUCCESS"
            went_well = [f"{tool_name}({f_path}) 적용 완료"]
            went_wrong = []
            rules = []
            tags = [tool_name.lower()]

        metrics: dict[str, Any] = {}
        if isinstance(result, dict):
            for k in (
                "dry_run",
                "applied",
                "rolled_back",
                "partial",
                "tests_total",
                "tests_passed_before",
                "tests_passed_after",
                "policy",
            ):
                if k in result:
                    metrics[k] = result[k]

        try:
            saved = save_edit_retrospective(
                file_path=f_path,
                task_type="APPLY_PROPOSAL" if tool_name == "apply_source_proposal" else tool_name.upper(),
                outcome=outcome,
                went_well=went_well,
                went_wrong=went_wrong,
                root_cause=str((result or {}).get("reason") or "") if isinstance(result, dict) else "",
                learned_rules=rules,
                tags=tags,
                audit_id=aid,
                metrics=metrics,
            )
            created.append(saved)
        except Exception:  # noqa: BLE001
            LOGGER.warning("자동 수정 회고 저장 실패: tool=%s file=%s", tool_name, f_path, exc_info=True)

    return created


# MCP 도구로 노출할 함수 (json 문자열 또는 dict 반환 호환)
def source_retrospective_save(
    file_path: str,
    outcome: str = "SUCCESS",
    went_well: list[str] | None = None,
    went_wrong: list[str] | None = None,
    root_cause: str = "",
    learned_rules: list[str] | None = None,
    tags: list[str] | None = None,
    task_type: str = "MANUAL_RETROSPECTIVE",
    audit_id: str | None = None,
) -> dict[str, Any]:
    """수정 이력의 잘된 점·잘못한 점·교훈을 MongoDB 회고 이력에 저장한다."""
    return save_edit_retrospective(
        file_path=file_path,
        task_type=task_type,
        outcome=outcome,
        went_well=went_well,
        went_wrong=went_wrong,
        root_cause=root_cause,
        learned_rules=learned_rules,
        tags=tags,
        audit_id=audit_id,
    )


def source_retrospective_recall(
    file_path: str,
    limit: int = 10,
) -> dict[str, Any]:
    """수정 전 대상 파일·모듈의 과거 실수, 잘된 점, 재발 방지 규칙을 회상한다."""
    return recall_before_edit(file_path=file_path, limit=limit)


def source_growth_summary(limit: int = 20) -> dict[str, Any]:
    """누적 수정 회고 통계와 반복 실수로부터 진화한 규칙 목록을 조회한다."""
    return growth_summary(limit=limit)


# =============================================================================
# Phase 2: 반복 실수(recurrence_count >= 2) 자동 제어 가드 (off / audit / enforce)
# =============================================================================
VALID_GUARD_MODES = ("off", "audit", "enforce")


def get_guard_mode() -> str:
    """환경변수 SPS_EDIT_GROWTH_GUARD_MODE에서 가드 모드를 읽는다. 기본값은 audit."""
    import os
    raw = str(os.getenv("SPS_EDIT_GROWTH_GUARD_MODE", "audit")).strip().lower()
    return raw if raw in VALID_GUARD_MODES else "audit"


def check_edit_growth_guard(
    file_path: str,
    *,
    tool_name: str = "source_patch",
    acknowledged_guard: bool = False,
    mode: str | None = None,
) -> dict[str, Any]:
    """수정 직전 반복 실수 이력(recurrence_count >= 2)을 검사해 모드별로 제어한다.

    - off     : 검사 없이 통과
    - audit   : 경고를 반환하고 통과 (운영 기본값)
    - enforce : 경고가 있고 acknowledged_guard=False이면 PermissionError로 차단
    """
    active_mode = (mode or get_guard_mode()).strip().lower()
    if active_mode not in VALID_GUARD_MODES:
        active_mode = "audit"

    if active_mode == "off":
        return {
            "mode": "off",
            "allowed": True,
            "blocked": False,
            "warnings": [],
            "file_path": file_path,
        }

    recalled = recall_before_edit(file_path)
    warnings = list(recalled.get("evolved_guard_warnings") or [])

    # enforce 모드에서 반복 실수 경고가 존재하고 명시적 확인이 없으면 차단한다.
    if active_mode == "enforce" and warnings and not acknowledged_guard:
        joined = " | ".join(warnings[:3])
        raise PermissionError(
            f"[EDIT_GROWTH_GUARD:enforce] 반복 실수 가드 차단({tool_name} -> {file_path}): {joined}"
        )

    return {
        "mode": active_mode,
        "allowed": True,
        "blocked": False,
        "acknowledged_guard": bool(acknowledged_guard),
        "warnings": warnings,
        "file_path": recalled.get("file_path", file_path),
    }
