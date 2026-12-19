"""
===============================================================================
@file    reconcile_hyundai_terms.py
@desc    현대해상 크롤링 출력 디렉토리(/data/vm_project/crawler/multi/output/hyundai)
         에서 디스크에는 정상 PDF로 존재하지만 terms.json에는 누락된 파일(-6건 등)을
         탐지하고, 파일명 규칙에서 메타데이터를 복원해 terms.json에 안전하게
         병합합니다. 기본값은 dry-run이며 --apply 지정 시에만 백업 후 갱신합니다.
@usage   python3 /data/vm_project/crawler/multi/reconcile_hyundai_terms.py
         python3 /data/vm_project/crawler/multi/reconcile_hyundai_terms.py --apply
===============================================================================
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import shutil
from typing import Any, Dict, List, Set, Tuple

# 현대해상 약관 출력 루트 및 메타데이터 파일 경로
BASE_DIR = Path('/data/vm_project/crawler/multi/output/hyundai')
TERMS_PATH = BASE_DIR / 'terms.json'


def validate_pdf_integrity(pdf_path: Path) -> Tuple[bool, str]:
    """
    PDF 파일의 0바이트 여부, %PDF- 헤더, %%EOF 종단 마커를 검사합니다.

    Args:
        pdf_path: 검사할 PDF 파일 경로

    Returns:
        (정상 여부, 판정 사유) 튜플
    """
    size = pdf_path.stat().st_size
    if size == 0:
        return False, '0바이트 빈 파일'

    try:
        with pdf_path.open('rb') as fp:
            # 1) 파일 선두 시그니처(%PDF-) 검증으로 HTML/에러 응답 저장 차단
            if not fp.read(8).startswith(b'%PDF-'):
                return False, '매직바이트 불일치(%PDF- 없음)'
            # 2) 파일 말단 2KB 내 %%EOF 존재 여부로 불완전 다운로드 탐지
            fp.seek(max(0, size - 2048))
            if b'%%EOF' not in fp.read():
                return False, '%%EOF 종단 마커 누락'
        return True, 'OK'
    except OSError as exc:
        return False, f'파일 읽기 오류: {exc}'


def load_existing_terms(terms_path: Path) -> List[Dict[str, Any]]:
    """
    기존 terms.json을 읽어 레코드 리스트로 반환합니다.

    Args:
        terms_path: terms.json 경로

    Returns:
        기존 레코드 리스트
    """
    if not terms_path.exists():
        raise FileNotFoundError(f'terms.json 파일이 없습니다: {terms_path}')
    data = json.loads(terms_path.read_text(encoding='utf-8'))
    if not isinstance(data, list):
        raise ValueError(f'terms.json 최상위 타입이 list가 아닙니다: {type(data).__name__}')
    return data


def collect_recorded_filenames(terms: List[Dict[str, Any]]) -> Set[str]:
    """
    terms.json에 이미 기록된 파일명 집합(소문자)을 수집합니다.

    Args:
        terms: terms.json 레코드 리스트

    Returns:
        소문자 파일명 집합
    """
    recorded: Set[str] = set()
    # 크롤러 버전별 경로/파일명 필드 차이를 흡수하기 위한 후보 키 목록
    candidate_keys = ('fileName', 'filename', 'localPath', 'savedPath', 'path')
    for item in terms:
        for key in candidate_keys:
            raw_val = str(item.get(key) or '').strip()
            if raw_val:
                recorded.add(Path(raw_val).name.lower())
    return recorded


def build_record_from_pdf(pdf_path: Path, base_dir: Path) -> Dict[str, Any]:
    """
    누락 PDF 파일명(status__title__period__docType.pdf)에서 병합 레코드를 복원합니다.

    Args:
        pdf_path: 누락된 PDF 파일 경로
        base_dir: 상대 경로 산출 기준 디렉토리

    Returns:
        terms.json에 병합할 레코드 딕셔너리
    """
    parts = pdf_path.stem.split('__')
    status = parts[0] if len(parts) >= 1 else 'unknown'
    title = parts[1] if len(parts) >= 2 else pdf_path.stem
    period = parts[2] if len(parts) >= 3 else ''
    doc_type = parts[3] if len(parts) >= 4 else '약관'

    return {
        'insurer': 'hyundai',
        'status': status,
        'title': title,
        'period': period,
        'docType': doc_type,
        'fileName': pdf_path.name,
        'localPath': str(pdf_path.relative_to(base_dir)),
        # 원본 URL은 로그 미기록 상태이므로 빈 문자열 대신 출처 마커 기록
        'pdfUrl': 'RECOVERED_FROM_DISK',
        'fileSize': pdf_path.stat().st_size,
        'recoveredBy': 'reconcile_hyundai_terms.py',
        'recoveredAt': datetime.now().isoformat(timespec='seconds'),
    }


def backup_terms_file(terms_path: Path) -> Path:
    """
    원본 terms.json을 타임스탬프 백업 파일로 복사합니다.

    Args:
        terms_path: 원본 terms.json 경로

    Returns:
        생성된 백업 파일 경로
    """
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = terms_path.with_name(f'{terms_path.name}.bak_{ts}')
    shutil.copy2(terms_path, backup_path)
    return backup_path


def main() -> None:
    """
    누락된 정상 PDF를 탐지해 dry-run 출력 또는 백업 후 terms.json 병합을 수행합니다.
    """
    parser = argparse.ArgumentParser(description='누락 PDF를 terms.json에 안전 병합합니다.')
    parser.add_argument('--apply', action='store_true', help='실제 terms.json 갱신 실행')
    args = parser.parse_args()

    terms = load_existing_terms(TERMS_PATH)
    recorded_names = collect_recorded_filenames(terms)
    disk_pdfs = sorted(BASE_DIR.rglob('*.pdf'))

    # 디스크에만 존재하는 PDF를 무결성 기준으로 정상/손상 분류
    missing_valid: List[Path] = []
    missing_invalid: List[Tuple[Path, str]] = []
    for pdf_path in disk_pdfs:
        if pdf_path.name.lower() in recorded_names:
            continue
        ok, reason = validate_pdf_integrity(pdf_path)
        (missing_valid if ok else missing_invalid).append(pdf_path if ok else (pdf_path, reason))

    print(f'[점검] terms={len(terms)}건 | disk_pdf={len(disk_pdfs)}개 | 누락정상={len(missing_valid)}개 | 누락손상={len(missing_invalid)}개')
    if not missing_valid:
        return

    new_records = [build_record_from_pdf(p, BASE_DIR) for p in missing_valid]
    for rec in new_records:
        print(f"  + [{rec['status']}] {rec['title']} ({rec['fileName']})")

    if not args.apply:
        print('[DRY-RUN] 변경 없음. 반영하려면 --apply 옵션을 사용하세요.')
        return

    # 원본 손실 방지를 위해 백업 후 병합 저장
    backup_path = backup_terms_file(TERMS_PATH)
    merged = terms + new_records
    TERMS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'[DONE] 백업={backup_path.name} | {len(terms)} -> {len(merged)}건')


if __name__ == '__main__':
    main()
