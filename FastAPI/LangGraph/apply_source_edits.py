"""재사용 소스 수정·파일 이동 도구 (LuckyBoys 2026-11-22 "소스가 왜 이렇게 많아!!" → 1·2안).

목적: 수정마다 1회용 apply_*.py 를 새로 만들지 않고, 바꿀 내용을 표준입력 JSON 으로 넘겨 이 파일 하나로 처리한다.
입력(표준입력 JSON):
  {"apply": false,                       # false(기본) = dry-run, true = 실제 반영
   "backup_name": "작업이름",             # 백업 폴더 harness/backups/<backup_name>/
   "edits": [{"path": "상대경로", "old": "기존 문자열", "new": "새 문자열"}],   # 각 old 는 정확히 1번 있어야 함
   "moves": [{"from": "상대경로", "to_dir": "상대 폴더"}]}                     # 지우지 않고 옮김(같은 이름 있으면 중단)
순서: 입력 검사 → 교체 대상 1번 확인·이동 가능 확인(dry-run 은 여기까지) → 원본 백업 → 교체 → .py 문법 검사
      → 실패 시 모든 수정 원복 → 이동.
주의: 경로는 프로젝트 루트 아래 상대경로만(절대경로·'..' 금지). 이동은 수정이 모두 성공한 뒤에만 한다.
"""
from __future__ import annotations

import json
import py_compile
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _safe_path(root: Path, rel: Any) -> Path:
    """루트 아래 상대경로만 허용한다. 잘못된 입력(빈 값·절대경로·'..') → ValueError."""
    if not isinstance(rel, str) or not rel.strip():
        raise ValueError("path must be non-empty text")
    candidate = Path(rel)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError(f"path must be relative inside project: {rel!r}")
    return root / candidate


def check_plan(root: Path, plan: Any) -> list[str]:
    """계획을 검사하고 확인 결과 줄을 돌려준다(파일은 바꾸지 않음). 문제가 있으면 ValueError."""
    if not isinstance(plan, dict):
        raise ValueError("plan must be a JSON object")
    edits, moves = plan.get("edits", []), plan.get("moves", [])
    if not isinstance(edits, list) or not isinstance(moves, list) or not (edits or moves):
        raise ValueError("edits/moves must be lists and not both empty")
    if not isinstance(plan.get("backup_name"), str) or not plan["backup_name"].strip() or "/" in plan["backup_name"]:
        raise ValueError("backup_name must be a simple non-empty name")
    lines: list[str] = []
    texts: dict[Path, str] = {}
    for i, edit in enumerate(edits, 1):
        if not isinstance(edit, dict) or not isinstance(edit.get("old"), str) or not edit["old"] \
                or not isinstance(edit.get("new"), str):
            raise ValueError(f"edit {i} needs non-empty old and text new")
        path = _safe_path(root, edit.get("path"))
        if not path.is_file():
            raise ValueError(f"edit {i}: file not found {edit['path']}")
        text = texts.get(path, path.read_text(encoding="utf-8"))
        count = text.count(edit["old"])
        lines.append(f"E{i} {edit['path']}: occurrences={count}")
        if count != 1:
            raise ValueError(f"edit {i}: old must occur exactly once (found {count})")
        texts[path] = text.replace(edit["old"], edit["new"], 1)   # 같은 파일 다음 수정은 바뀐 내용 기준
    for i, move in enumerate(moves, 1):
        if not isinstance(move, dict):
            raise ValueError(f"move {i} must be an object")
        src, dest_dir = _safe_path(root, move.get("from")), _safe_path(root, move.get("to_dir"))
        if not src.is_file():
            raise ValueError(f"move {i}: file not found {move['from']}")
        if (dest_dir / src.name).exists():
            raise ValueError(f"move {i}: target already exists {dest_dir / src.name}")
        lines.append(f"M{i} {move['from']} -> {move['to_dir']}/")
    return lines


def apply_plan(root: Path, plan: dict) -> list[str]:
    """검사 후 백업 → 교체 → 문법 검사(실패 시 원복) → 이동."""
    lines = check_plan(root, plan)
    backup_dir = root / "harness/backups" / plan["backup_name"]
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    backups: dict[Path, Path] = {}
    new_texts: dict[Path, str] = {}
    for edit in plan.get("edits", []):
        path = _safe_path(root, edit["path"])
        new_texts[path] = new_texts.get(path, path.read_text(encoding="utf-8")).replace(edit["old"], edit["new"], 1)
    if new_texts:
        backup_dir.mkdir(parents=True, exist_ok=True)
    for path, text in new_texts.items():
        backups[path] = backup_dir / f"{path.stem}_{stamp}{path.suffix}"
        shutil.copy2(path, backups[path])
        path.write_text(text, encoding="utf-8")
    try:
        for path in new_texts:
            if path.suffix == ".py":
                py_compile.compile(str(path), doraise=True)
    except py_compile.PyCompileError as exc:
        for path, backup in backups.items():
            shutil.copy2(backup, path)
        raise ValueError(f"ROLLBACK: syntax error {exc}") from exc
    for move in plan.get("moves", []):
        src, dest_dir = _safe_path(root, move["from"]), _safe_path(root, move["to_dir"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest_dir / src.name))
    lines.append("APPLIED: backups=" + ", ".join(str(b) for b in backups.values()) if backups else "APPLIED: moves only")
    return lines


def main() -> int:
    """표준입력 JSON 을 읽어 dry-run 또는 apply."""
    try:
        plan = json.loads(sys.stdin.read() or "{}")
        lines = apply_plan(ROOT, plan) if isinstance(plan, dict) and plan.get("apply") is True \
            else check_plan(ROOT, plan) + ["DRY_RUN: 반영하지 않았습니다"]
    except (ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}")
        return 1
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
