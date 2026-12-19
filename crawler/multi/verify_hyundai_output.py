"""
===============================================================================
@file    verify_hyundai_output.py
@desc    현대해상 크롤링 결과 디렉토리(/data/vm_project/crawler/multi/output/hyundai)의
         데이터 무결성과 JSON-파일 정합성을 전수 검사합니다.
         1. 모든 PDF 파일의 0바이트 여부, %PDF- 매직바이트, %%EOF 종단 마커 확인
         2. terms.json / failed_terms.json 건수, 빈 pdfUrl, 중복 URL/제목 점검
         3. terms.json 레코드 수와 실제 유효 PDF 파일 수의 교차 비교 리포트 출력
@usage   python3 /data/vm_project/crawler/multi/verify_hyundai_output.py
===============================================================================
"""
from collections import Counter
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

# 검사 대상 현대해상 출력 루트 디렉토리 및 JSON 메타데이터 파일 경로
BASE_DIR = Path('/data/vm_project/crawler/multi/output/hyundai')
TERMS_PATH = BASE_DIR / 'terms.json'
FAILED_PATH = BASE_DIR / 'failed_terms.json'


def load_json_list(path: Path) -> Tuple[List[Dict[str, Any]], bool]:
    """
    지정된 경로의 JSON 파일을 읽어 리스트 형태로 반환합니다.

    파일이 없거나 JSON 파싱 오류, 최상위 타입 불일치(list 아님) 발생 시
    예외로 중단되지 않고 빈 리스트와 False를 반환하여 다음 검사를 이어갑니다.

    Args:
        path: 읽어올 JSON 파일 경로

    Returns:
        (데이터 리스트, 파일 존재 및 정상 파싱 여부) 튜플
    """
    if not path.exists():
        return [], False
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, list):
            return data, True
        print(f'[WARN] {path.name} 최상위 구조가 리스트가 아닙니다.')
        return [], False
    except Exception as exc:
        print(f'[ERROR] {path.name} JSON 파싱 실패: {exc}')
        return [], False


def validate_pdf_file(pdf_path: Path) -> Tuple[bool, str, int]:
    """
    단일 PDF 파일의 무결성(빈 파일, 헤더, 종단 마커)을 검사합니다.

    네트워크 타임아웃이나 서버 에러 시 HTML 페이지가 .pdf 확장자로 저장되거나
    다운로드가 중간에 끊기는 문제를 잡아내기 위해 헤더(%PDF-)와 푸터(%%EOF)를 확인합니다.

    Args:
        pdf_path: 검사할 PDF 파일 경로

    Returns:
        (유효 여부, 상태 메시지, 파일 크기 바이트) 튜플
    """
    size = pdf_path.stat().st_size
    if size == 0:
        return False, '0바이트 빈 파일', size

    try:
        with pdf_path.open('rb') as f:
            # 파일 앞부분 8바이트로 PDF 매직바이트(%PDF-) 확인
            head = f.read(8)
            if not head.startswith(b'%PDF-'):
                preview = head.decode('utf-8', errors='replace').strip()
                return False, f'매직바이트 불일치(head={preview!r})', size

            # 파일 끝부분 2KB를 읽어 %%EOF 종단 마커 존재 여부로 불완전 다운로드 감지
            f.seek(max(0, size - 2048))
            tail = f.read()
            if b'%%EOF' not in tail:
                return False, '%%EOF 누락(불완전 다운로드 의심)', size

        return True, 'OK', size
    except OSError as exc:
        return False, f'파일 읽기 오류: {exc}', size


def check_json_consistency(
    terms: List[Dict[str, Any]],
    failed: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    terms.json과 failed_terms.json의 필수 값 누락 및 중복 여부를 점검합니다.

    Args:
        terms: 정상 수집 레코드 리스트 (terms.json)
        failed: 실패 격리 레코드 리스트 (failed_terms.json)

    Returns:
        건수, 성공률, 빈 URL 수, 중복 URL/제목 통계가 담긴 딕셔너리
    """
    # pdfUrl이 없거나 공백뿐인 비정상 레코드 탐지
    empty_url_items = [
        item for item in terms
        if not str(item.get('pdfUrl') or '').strip()
    ]

    # 동일 URL이 2회 이상 기록된 중복 수집 건 집계
    urls = [str(item.get('pdfUrl') or '').strip() for item in terms if item.get('pdfUrl')]
    dup_urls = {url: cnt for url, cnt in Counter(urls).items() if cnt > 1}

    # 동일 상품명(title) 중복 집계
    titles = [str(item.get('title') or '').strip() for item in terms if item.get('title')]
    dup_titles = {t: cnt for t, cnt in Counter(titles).items() if cnt > 1}

    total = len(terms) + len(failed)
    success_rate = (len(terms) / total * 100.0) if total > 0 else 0.0

    return {
        'terms_count': len(terms),
        'failed_count': len(failed),
        'total_count': total,
        'success_rate': success_rate,
        'empty_url_count': len(empty_url_items),
        'dup_url_count': len(dup_urls),
        'dup_title_count': len(dup_titles),
        'dup_urls_sample': list(dup_urls.items())[:5],
    }


def main() -> None:
    """
    현대해상 출력 디렉토리 전체에 대한 JSON 정합성, PDF 무결성, 교차 검증을 실행합니다.
    """
    print('=' * 70)
    print(f'[검사 대상] {BASE_DIR}')
    print('=' * 70)

    if not BASE_DIR.exists():
        print(f'[ERROR] 디렉토리가 존재하지 않습니다: {BASE_DIR}')
        return

    # 1) JSON 파일 로드 및 정합성 검사
    terms, terms_ok = load_json_list(TERMS_PATH)
    failed, failed_ok = load_json_list(FAILED_PATH)
    summary = check_json_consistency(terms, failed)

    print('\n[1. JSON 정합성 요약]')
    print(f"  - terms.json       : {'존재' if terms_ok else '없음/오류'} ({summary['terms_count']}건)")
    print(f"  - failed_terms.json: {'존재' if failed_ok else '없음/오류'} ({summary['failed_count']}건)")
    print(f"  - 전체 레코드      : {summary['total_count']}건 (수집 성공률: {summary['success_rate']:.1f}%)")
    print(f"  - terms 빈 pdfUrl  : {summary['empty_url_count']}건")
    print(f"  - 중복 pdfUrl      : {summary['dup_url_count']}종")
    print(f"  - 중복 title       : {summary['dup_title_count']}종")
    if summary['dup_urls_sample']:
        print('  - 중복 URL 샘플(최대 5건):')
        for u, c in summary['dup_urls_sample']:
            print(f'      ({c}회) {u}')

    # 2) 실제 디스크 PDF 파일 전수 무결성 검사 (하위 디렉토리 재귀 탐색)
    pdf_files = sorted(BASE_DIR.rglob('*.pdf'))
    valid_count = 0
    invalid_list: List[Tuple[Path, str, int]] = []
    total_bytes = 0

    for pdf_path in pdf_files:
        ok, reason, size = validate_pdf_file(pdf_path)
        total_bytes += size
        if ok:
            valid_count += 1
        else:
            invalid_list.append((pdf_path, reason, size))

    print('\n[2. PDF 파일 무결성 요약]')
    print(f'  - 탐색된 PDF 파일  : {len(pdf_files)}개')
    print(f'  - 정상 PDF (%PDF)  : {valid_count}개')
    print(f'  - 비정상/손상 PDF  : {len(invalid_list)}개')
    print(f'  - 총 용량          : {total_bytes / (1024 * 1024):.2f} MB')

    if invalid_list:
        print('  - 비정상 파일 목록(최대 20건):')
        for path, reason, size in invalid_list[:20]:
            print(f'      [{reason}] {size} bytes | {path.relative_to(BASE_DIR)}')

    # 3) JSON 건수와 실제 유효 PDF 파일 수 교차 검증
    diff = summary['terms_count'] - valid_count
    print('\n[3. 교차 검증]')
    if diff == 0 and not invalid_list and summary['empty_url_count'] == 0:
        print('  - 결과: 정상 (terms.json 건수와 유효 PDF 파일 수 일치, 오류 없음)')
    else:
        print(f'  - terms.json 대비 유효 PDF 차이: {diff:+d}건 (미다운로드 또는 중복/손상 확인 필요)')
    print('=' * 70)


if __name__ == '__main__':
    main()
