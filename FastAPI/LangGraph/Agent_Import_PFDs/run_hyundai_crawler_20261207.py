"""
목적: FastAPI/LangGraph 실행 허용 경로에서 crawler/multi 현대해상 어댑터를
      백그라운드 분리 워커(start_new_session=True)로 기동하고 상태를 조회한다.
입력: stdin JSON (선택: {"mode": "start"|"status", "target": "hyundai", "limit": 5, "sale_status": "all", "download": true})
출력: 워커 상태 및 수집/RAG 동기화 요약 JSON
주의:
  1. MCP 120초 제한을 피하기 위해 start 모드는 분리 워커를 띄우고 즉시 반환한다.
  2. 루트 config.py와 common/common_function.py(write_json_atomic, now_kst_iso)를 사용한다.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402 - 루트 공통 설정 사용
from common.common_function import now_kst_iso, write_json_atomic  # noqa: E402
from crawler.multi.run_insurer_crawler import OUTPUT_DIR, organize_output_pdfs_into_folders, run_crawler, sync_terms_to_rag  # noqa: E402

STATUS_DIR = Path(config.OUTPUT_PATH) / "insurance_docs" / "_worker_status"


def _status_path(target: str) -> Path:
    """대상 보험사 워커의 상태 JSON 파일 경로를 반환한다."""
    return STATUS_DIR / f"{target}_crawler_status.json"


def _log_path(target: str) -> Path:
    """대상 보험사 워커의 표준 출력/오류 로그 파일 경로를 반환한다."""
    return STATUS_DIR / f"{target}_crawler_worker.log"


def _is_pid_alive(pid: int | None) -> bool:
    """지정한 PID 프로세스가 현재 살아있는지 os.kill(pid, 0)으로 확인한다."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _run_worker(params: dict) -> int:
    """
    목적: 분리된 백그라운드 워커 프로세스 내부에서 실제 크롤링과 RAG 드라이런을 순차 실행한다.
    입력: params (target, limit, sale_status, download 포함 딕셔너리)
    출력: 성공 시 0, 예외 발생 시 1 (결과·오류는 _status_path에 원자적으로 기록)
    """
    target = str(params.get("target", "hyundai"))
    limit = int(params.get("limit", 5))
    sale_status = str(params.get("sale_status", "all"))
    doc_types = str(params.get("doc_types", "all"))
    download = bool(params.get("download", True))
    sync_rag = bool(params.get("sync_rag", True))
    rebuild_faiss = bool(params.get("rebuild_faiss", True))
    st_path = _status_path(target)

    try:
        crawl_summary = run_crawler(
            targets=target,
            limit=limit,
            download=download,
            sale_status=sale_status,
            doc_types=doc_types,
        )
        rag_dry_run = (
            sync_terms_to_rag(insurer=target, dry_run=True)
            if (OUTPUT_DIR / target / "pdfs").exists()
            else None
        )
        rag_applied = (
            sync_terms_to_rag(insurer=target, dry_run=False, rebuild_faiss=rebuild_faiss)
            if sync_rag and (OUTPUT_DIR / target / "pdfs").exists()
            else None
        )
        write_json_atomic(
            st_path,
            {
                "state": "completed",
                "target": target,
                "limit": limit,
                "sale_status": sale_status,
                "doc_types": doc_types,
                "finished_at": now_kst_iso(),
                "crawl_summary": crawl_summary,
                "rag_sync_dry_run": rag_dry_run,
                "rag_sync_applied": rag_applied,
            },
        )
        return 0
    except Exception as exc:
        write_json_atomic(
            st_path,
            {
                "state": "failed",
                "target": target,
                "finished_at": now_kst_iso(),
                "error": f"{type(exc).__name__}: {exc}",
            },
        )
        return 1


def _start_background(params: dict) -> dict:
    """
    목적: 크롤러 워커를 새 세션(start_new_session=True)으로 기동하고 즉시 상태 정보를 반환한다.
    주의: 이미 동일 보험사 워커가 살아있으면 중복 실행하지 않고 기존 상태를 반환한다.
    """
    target = str(params.get("target", "hyundai"))
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    st_path = _status_path(target)
    if st_path.exists():
        prev = json.loads(st_path.read_text(encoding="utf-8"))
        if prev.get("state") == "running" and _is_pid_alive(prev.get("pid")):
            return {"already_running": True, **prev}

    lg_path = _log_path(target)
    with lg_path.open("a", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [sys.executable, __file__, "--worker", json.dumps(params, ensure_ascii=False)],
            cwd=str(ROOT),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )

    state = {
        "state": "running",
        "pid": proc.pid,
        "target": target,
        "limit": int(params.get("limit", 5)),
        "sale_status": str(params.get("sale_status", "all")),
        "doc_types": str(params.get("doc_types", "all")),
        "started_at": now_kst_iso(),
        "log_path": str(lg_path),
        "status_path": str(st_path),
    }
    write_json_atomic(st_path, state)
    return state


def _read_status(target: str) -> dict:
    """저장된 워커 상태 JSON과 최근 로그 20줄(log_tail)을 읽어 반환한다."""
    st_path = _status_path(target)
    lg_path = _log_path(target)
    if not st_path.exists():
        return {"state": "not_started", "target": target}
    data = json.loads(st_path.read_text(encoding="utf-8"))
    if data.get("state") == "running" and not _is_pid_alive(data.get("pid")):
        data["pid_alive"] = False
    if lg_path.exists():
        lines = lg_path.read_text(encoding="utf-8", errors="replace").splitlines()
        data["log_tail"] = lines[-20:]
    return data


def main() -> int:
    """진입점: --worker 인자가 있으면 워커를 실행하고, 없으면 stdin JSON의 mode(start/status)를 처리한다."""
    if len(sys.argv) >= 3 and sys.argv[1] == "--worker":
        return _run_worker(json.loads(sys.argv[2]))

    raw = sys.stdin.read().strip()
    params = json.loads(raw) if raw else {}
    mode = str(params.get("mode", "start")).strip().lower()
    target = str(params.get("target", "hyundai"))

    if mode == "status":
        result = _read_status(target)
    elif mode == "start":
        result = _start_background(params)
    elif mode == "organize":
        dry_run = bool(params.get("dry_run", True))
        result = organize_output_pdfs_into_folders(insurer=target, dry_run=dry_run)
    else:
        raise ValueError("mode must be 'start', 'status', or 'organize'")

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
