"""
목적: 멀티 보험사 약관 크롤러 실행 및 수집된 유효 PDF의 RAG 문서 디렉터리 동기화
주의:
  1. 루트 config.py(OUTPUT_PATH)와 common/common_function.py(inspect_pdf_file 등)를 사용한다.
  2. 원본 수집 PDF(crawler/multi/output/)는 수정·삭제하지 않고 보존한다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # 루트 공통 설정 사용
from common.common_function import inspect_pdf_file, now_kst_iso, write_json_atomic

CRAWLER_DIR = ROOT / "crawler"
OUTPUT_DIR = CRAWLER_DIR / "multi" / "output"
VALID_SALE_STATUSES = {"all", "selling", "discontinued"}
VALID_DOC_TYPES = {"all", "terms"}
DOC_FOLDER_NAMES = ("약관", "상품설명서", "핵심설명서", "상품요약서", "사업방법")


def _normalize_doc_folder(raw_doc_type: str) -> str:
    """문서유형 문자열을 5개 표준 하위 폴더명(약관/상품설명서/핵심설명서/상품요약서/사업방법)으로 정규화한다."""
    normalized = (raw_doc_type or "").replace(" ", "").strip()
    if "핵심설명서" in normalized:
        return "핵심설명서"
    if "상품설명서" in normalized or "설명서" in normalized:
        return "상품설명서"
    if "상품요약서" in normalized or "요약서" in normalized:
        return "상품요약서"
    if "사업방법" in normalized or "사용방법" in normalized:
        return "사업방법"
    return "약관"


def organize_output_pdfs_into_folders(insurer: str = "hyundai", dry_run: bool = True, source_dir: Path | None = None) -> dict:
    """
    목적: crawler/multi/output/<insurer>/pdfs 루트에 평면 저장된 기존 PDF 파일을
          {selling|discontinued}/{약관|상품설명서|핵심설명서|상품요약서|사업방법} 하위 폴더로 정리한다.
    주의: 이미 하위 폴더에 배치된 파일은 건드리지 않으며, 실제 이동 시 원본 삭제 없이 폴더 위치만 재배치한다.
    """
    src_base = source_dir if source_dir is not None else (OUTPUT_DIR / insurer)
    pdf_dir = src_base / "pdfs"
    if not pdf_dir.exists():
        return {"insurer": insurer, "dry_run": dry_run, "moved_count": 0, "existing_nested_count": 0, "moved": []}

    flat_pdfs = sorted(p for p in pdf_dir.glob("*.pdf") if p.is_file())
    nested_pdfs = sorted(p for p in pdf_dir.rglob("*.pdf") if p.is_file() and p.parent != pdf_dir)
    moved: list[dict] = []
    skipped: list[dict] = []

    for pdf_path in flat_pdfs:
        try:
            inspect_pdf_file(pdf_path)
        except ValueError as exc:
            skipped.append({"file": pdf_path.name, "reason": str(exc)})
            continue
        group_meta = _parse_pdf_group_metadata(pdf_path.name, insurer)
        sale_folder = group_meta["sale_status"] if group_meta["sale_status"] in {"selling", "discontinued"} else "selling"
        doc_folder = _normalize_doc_folder(group_meta["doc_type"])
        dst_dir = pdf_dir / sale_folder / doc_folder
        dst_path = dst_dir / pdf_path.name
        moved.append({"file": pdf_path.name, "from": str(pdf_path), "to": str(dst_path), "sale_status": sale_folder, "doc_type": doc_folder})
        if not dry_run:
            dst_dir.mkdir(parents=True, exist_ok=True)
            if dst_path.exists() and dst_path.stat().st_size == pdf_path.stat().st_size:
                pdf_path.unlink()
            else:
                shutil.move(str(pdf_path), str(dst_path))

    summary_counts: dict[str, int] = {}
    for p in pdf_dir.rglob("*.pdf"):
        if p.is_file() and p.parent != pdf_dir:
            rel_key = p.parent.relative_to(pdf_dir).as_posix()
            summary_counts[rel_key] = summary_counts.get(rel_key, 0) + 1
    return {"insurer": insurer, "dry_run": dry_run, "moved_count": len(moved), "skipped_count": len(skipped), "existing_nested_count": len(nested_pdfs), "folder_counts": summary_counts, "moved": moved, "skipped": skipped}


def _parse_pdf_group_metadata(pdf_name: str, insurer: str, term_meta: dict | None = None) -> dict:
    """파일명 또는 terms.json 메타데이터에서 상품명·문서유형·판매상태·기간 그룹 정보를 추출한다."""
    meta = dict(term_meta or {})
    stem = Path(pdf_name).stem
    parts = stem.split("__")
    sale_status = str(meta.get("saleStatus") or (parts[0] if len(parts) >= 4 and parts[0] in {"selling", "discontinued"} else "unknown"))
    product_name = str(meta.get("productName") or (parts[1] if len(parts) >= 4 else stem)).strip()
    period = str(parts[2]) if len(parts) >= 4 else f"{meta.get('startDate', '')}_{meta.get('endDate', '현재')}".strip("_")
    doc_type = _normalize_doc_folder(str(meta.get("docType") or (parts[3] if len(parts) >= 4 else "약관")))
    return {
        "insurer": insurer,
        "insurer_name": str(meta.get("insurerName") or ("현대해상" if insurer == "hyundai" else insurer)),
        "product_name": product_name,
        "doc_type": doc_type,
        "sale_status": sale_status,
        "period": period,
        "title": str(meta.get("title") or f"{product_name} {doc_type}").strip(),
    }


def run_crawler(targets: str = "meritz,kb", limit: int = 5, download: bool = True, sale_status: str = "all", doc_types: str = "all") -> dict:
    """지정한 보험사 크롤러를 실행하고 수집 요약 결과를 반환한다."""
    if sale_status not in VALID_SALE_STATUSES:
        raise ValueError(f"sale_status must be one of {sorted(VALID_SALE_STATUSES)}")
    if doc_types not in VALID_DOC_TYPES:
        raise ValueError(f"doc_types must be one of {sorted(VALID_DOC_TYPES)}")
    cmd = [
        "npx", "tsx", "multi/multi_insurer_terms_crawler.ts",
        f"--target={targets}", f"--limit={limit}", f"--sale-status={sale_status}",
        f"--doc-types={doc_types}",
    ]
    if download:
        cmd.append("--download")

    proc = subprocess.run(cmd, cwd=CRAWLER_DIR, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        err_tail = (proc.stderr or "").strip()[-600:]
        out_tail = (proc.stdout or "").strip()[-400:]
        raise RuntimeError(f"크롤러 종료 코드 오류: {proc.returncode} | stderr={err_tail} | stdout={out_tail}")

    summary = {}
    for insurer in [t.strip() for t in targets.split(",") if t.strip()]:
        json_path = OUTPUT_DIR / insurer / "terms.json"
        if json_path.exists():
            items = json.loads(json_path.read_text(encoding="utf-8"))
            summary[insurer] = {
                "total": len(items),
                "downloaded": sum(1 for x in items if x.get("localPath")),
                "json_path": str(json_path),
            }
    return summary


def sync_terms_to_rag(
    insurer: str = "hyundai",
    dry_run: bool = True,
    source_dir: Path | None = None,
    rag_root: Path | None = None,
    rebuild_faiss: bool = False,
) -> dict:
    """
    목적: 수집된 보험사 약관 PDF를 검증(%PDF-/%%EOF)한 뒤 RAG 문서 디렉터리로 동기화한다.
    입력: insurer(보험사 ID), dry_run(True면 복사 없이 검증만 수행), source_dir/rag_root(테스트 주입용)
    출력: 검증 건수, 스킵 사유, 복사 경로, 매니페스트 경로를 담은 요약 딕셔너리
    """
    if not insurer or not isinstance(insurer, str):
        raise ValueError("insurer must be a non-empty string")
    src_base = source_dir if source_dir is not None else (OUTPUT_DIR / insurer)
    pdf_dir = src_base / "pdfs"
    if not pdf_dir.exists():
        raise FileNotFoundError(f"수집된 PDF 폴더가 없습니다: {pdf_dir}")

    target_base = rag_root if rag_root is not None else (Path(config.OUTPUT_PATH) / "insurance_docs" / insurer)
    terms_index: dict[str, dict] = {}
    terms_json = src_base / "terms.json"
    if terms_json.exists():
        for row in json.loads(terms_json.read_text(encoding="utf-8")):
            local_p = row.get("localPath")
            if local_p:
                terms_index[Path(local_p).name] = row

    valid_files, skipped, copied = [], [], []
    grouped_by_product: dict[str, list[dict]] = {}
    grouped_by_doc_type: dict[str, int] = {}
    grouped_by_sale_status: dict[str, int] = {}

    for pdf_path in sorted(p for p in pdf_dir.rglob("*.pdf") if p.is_file()):
        try:
            info = inspect_pdf_file(pdf_path)
        except ValueError as exc:
            skipped.append({"file": pdf_path.name, "reason": str(exc)})
            continue
        group_meta = _parse_pdf_group_metadata(pdf_path.name, insurer, terms_index.get(pdf_path.name))
        sale_folder = group_meta["sale_status"] if group_meta["sale_status"] in {"selling", "discontinued"} else "selling"
        doc_folder = _normalize_doc_folder(group_meta["doc_type"])
        rel_subpath = f"{sale_folder}/{doc_folder}/{pdf_path.name}"
        entry = {"file": pdf_path.name, "rel_path": rel_subpath, "bytes": info["bytes"], "sha256": info["sha256"], **group_meta}
        valid_files.append(entry)
        grouped_by_product.setdefault(group_meta["product_name"], []).append(
            {"file": pdf_path.name, "rel_path": rel_subpath, "doc_type": doc_folder, "sale_status": sale_folder, "period": group_meta["period"]}
        )
        grouped_by_doc_type[doc_folder] = grouped_by_doc_type.get(doc_folder, 0) + 1
        grouped_by_sale_status[sale_folder] = grouped_by_sale_status.get(sale_folder, 0) + 1
        if not dry_run:
            for s_dir in ("selling", "discontinued"):
                for d_dir in DOC_FOLDER_NAMES:
                    (target_base / s_dir / d_dir).mkdir(parents=True, exist_ok=True)
            dst_path = target_base / sale_folder / doc_folder / pdf_path.name
            if not dst_path.exists() or dst_path.stat().st_size != pdf_path.stat().st_size:
                shutil.copy2(pdf_path, dst_path)
                copied.append(str(dst_path))

    report = {
        "checked_at": now_kst_iso(),
        "insurer": insurer,
        "dry_run": dry_run,
        "valid_count": len(valid_files),
        "product_group_count": len(grouped_by_product),
        "sale_status_counts": grouped_by_sale_status,
        "doc_type_counts": grouped_by_doc_type,
        "grouped_by_product": grouped_by_product,
        "skipped": skipped,
        "copied": copied,
        "files": valid_files,
    }
    if not dry_run:
        target_base.mkdir(parents=True, exist_ok=True)
        write_json_atomic(target_base / "rag_sync_manifest.json", report)
        if rebuild_faiss and valid_files:
            from FastAPI.LangGraph.langgraph_long_term_memory_agent import build_insurance_faiss_index
            rag_root_dir = target_base.parent if target_base.name == insurer else target_base
            report["faiss_build"] = build_insurance_faiss_index(pdf_folder=rag_root_dir, force_rebuild=True)
    return report


if __name__ == "__main__":
    limit_val = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    targets_val = sys.argv[2] if len(sys.argv) > 2 else "meritz,kb"
    result = run_crawler(targets=targets_val, limit=limit_val, download=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))
