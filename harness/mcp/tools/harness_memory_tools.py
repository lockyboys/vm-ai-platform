# =============================================================================
# File Name   : harness/mcp/tools/harness_memory_tools.py
# Purpose     : SPS Harness 운영 지침·체크포인트·메모리 조회/갱신 도구 모듈
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261211 | Gemini | sps_harness_server.py 인라인 정의에서 독립 도구 모듈로 분리
# =============================================================================

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path("/data/vm_project")
HARNESS_ROOT = PROJECT_ROOT / "harness"
MEMORY_ROOT = HARNESS_ROOT / "memory"
INSTRUCTION_FILE = HARNESS_ROOT / "instructions" / "SPS_HARNESS_STANDARD.md"


def _checkpoint_directory() -> Path:
    """Return the auditable checkpoint directory."""
    return MEMORY_ROOT / "checkpoints"


def _dated_checkpoint_file(now: datetime | None = None) -> Path:
    """Use Korea Standard Time so one workday maps to one checkpoint file."""
    kst_now = now or datetime.now(ZoneInfo("Asia/Seoul"))
    return _checkpoint_directory() / f"current_{kst_now:%Y%m%d}.md"


def get_harness_instructions() -> str:
    """Read the official SPS Harness operating standard."""
    if not INSTRUCTION_FILE.exists():
        return "SPS Harness instruction file was not found."
    return INSTRUCTION_FILE.read_text(encoding="utf-8")


def get_current_checkpoint() -> str:
    """Return today's checkpoint, or the latest dated checkpoint when needed."""
    checkpoint_dir = _checkpoint_directory()
    dated_files = sorted(checkpoint_dir.glob("current_*.md")) if checkpoint_dir.exists() else []
    checkpoint_file = _dated_checkpoint_file()
    if not checkpoint_file.exists() and dated_files:
        checkpoint_file = dated_files[-1]
    # Read legacy data only until the one-time rename has been completed.
    if not checkpoint_file.exists():
        checkpoint_file = checkpoint_dir / "current.md"
    if not checkpoint_file.exists():
        return "No current checkpoint is registered."
    return checkpoint_file.read_text(encoding="utf-8")


def update_current_checkpoint(checkpoint_text: str) -> str:
    """Write today's dated checkpoint and prepend an auditable KST write time."""
    checkpoint_file = _dated_checkpoint_file()
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    written_at = datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
    # Preserve supplied history and record the time of every accepted write.
    timestamped_text = f"> Checkpoint updated at: {written_at} KST\n\n{checkpoint_text.lstrip()}"
    checkpoint_file.write_text(timestamped_text, encoding="utf-8")
    return checkpoint_file.read_text(encoding="utf-8")


def list_harness_memory() -> str:
    """List auditable SPS Harness memory files."""
    if not MEMORY_ROOT.exists():
        return json.dumps([], ensure_ascii=False)

    files = [
        str(path.relative_to(PROJECT_ROOT))
        for path in MEMORY_ROOT.rglob("*")
        if path.is_file()
    ]
    return json.dumps(sorted(files), ensure_ascii=False, indent=2)


def read_harness_memory(relative_path: str) -> str:
    """Read one file from the SPS Harness memory directory."""
    requested_path = (MEMORY_ROOT / relative_path).resolve()
    memory_root = MEMORY_ROOT.resolve()

    if memory_root not in requested_path.parents:
        raise ValueError("The requested path is outside Harness memory.")

    if not requested_path.exists():
        return "Requested memory file was not found."

    if not requested_path.is_file():
        return "Requested path is not a file."

    return requested_path.read_text(encoding="utf-8")
