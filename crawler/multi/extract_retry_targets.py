"""
===============================================================================
@file    extract_retry_targets.py
@desc    현대해상 크롤링 로그에서 추출한 타임아웃 대상 목록
         (/tmp/hyundai_timeout_targets.txt)와 실제 저장된 정상 PDF 파일명을
         비교하여, 이미 디스크에 확보된 상품은 제외하고 실제 미수집된 항목만
         /tmp/hyundai_retry_only.txt로 분리 저장합니다.
@usage   python3 /data/vm_project/crawler/multi/extract_retry_targets.py
@input   /tmp/hyundai_timeout_targets.txt (중복 제거된 타임아웃 로그 라인)
         /data/vm_project/crawler/multi/output/hyundai/**/*.pdf
@output  /tmp/hyundai_retry_only.txt (기저장분 제외 실제 재수집 대상)
===============================================================================
"""
import re
from pathlib import Path
from typing import List, Set

# 현대해상 약관 PDF가 저장되는 최상위 디렉토리 경로
BASE_DIR = Path('/data/vm_project/crawler/multi/output/hyundai')
# 1차 수집 로그에서 grep/sort -u로 추출한 타임아웃 대상 파일 경로
TARGETS_PATH = Path('/tmp/hyundai_timeout_targets.txt')
# 기저장 상품을 제외하고 실제 재수집이 필요한 항목만 기록할 출력 파일 경로
OUT_PATH = Path('/tmp/hyundai_retry_only.txt')


def normalize_name(text: str) -> str:
    """
    상품명과 PDF 파일명을 안전하게 비교하기 위해 정규화합니다.

    공백 및 특수문자(_, (), [], /, \\, :, -)를 모두 제거하고 소문자로 변환하여
    표기 차이(예: 띄어쓰기 유무, 괄호 형식)로 인한 매칭 누락을 방지합니다.

    Args:
        text: 정규화할 원본 상품명 또는 파일명 문자열

    Returns:
        비교용으로 정리된 소문자 핵심 문자열
    """
    return re.sub(r'[\s_()\[\]/\\:-]+', '', text).lower()


def collect_existing_pdf_keys(base_dir: Path) -> Set[str]:
    """
    지정된 디렉토리 하위의 0바이트 초과 정상 PDF 파일명 키 집합을 생성합니다.

    Args:
        base_dir: PDF 파일을 재귀적으로 탐색할 루트 디렉토리

    Returns:
        정규화된 PDF 파일명(확장자 제외) 집합
    """
    return {
        normalize_name(pdf_path.stem)
        for pdf_path in base_dir.rglob('*.pdf')
        # 0바이트 빈 파일은 정상 수집으로 보지 않고 재수집 대상에 남기기 위해 제외
        if pdf_path.stat().st_size > 0
    }


def main() -> None:
    """
    타임아웃 대상 파일을 읽어 기저장 상품을 제외하고 재수집 목록을 출력합니다.

    흐름:
      1. TARGETS_PATH 존재 여부를 확인하고 없으면 조기 종료합니다.
      2. output/hyundai 하위 정상 PDF의 정규화 키 집합을 만듭니다.
      3. 로그 라인에서 상품명 부분을 파싱해 기존 PDF 키에 포함되는지 검사합니다.
      4. 미수집으로 판정된 라인만 OUT_PATH에 저장하고 요약 건수를 출력합니다.
    """
    if not TARGETS_PATH.exists():
        print(f'[ERROR] 대상 파일 없음: {TARGETS_PATH}')
        return

    # 1) 이미 정상 저장된 PDF 파일명 집합을 메모리에 적재
    existing_keys = collect_existing_pdf_keys(BASE_DIR)

    retry_lines: List[str] = []
    skipped = 0

    # 2) 타임아웃 대상 로그를 한 줄씩 검사
    for raw_line in TARGETS_PATH.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line:
            continue

        # 로그 형식 예: [hyundai:selling:장기보험/상해성/상품명:p1] 탐색 행 1건 ...
        match = re.search(r'\[hyundai:[^:]+:([^]]+):p\d+\]', line)
        if not match:
            # 예상 로그 형식과 다른 경우 안전하게 재수집 대상에 유지
            retry_lines.append(line)
            continue

        # 카테고리 경로(대분류/중분류/상품명)에서 마지막 상품명만 추출
        product_part = match.group(1).split('/')[-1]
        key = normalize_name(product_part)

        # 기저장 PDF 파일명 안에 상품명 핵심 문자열이 이미 있으면 재시도에서 제외
        if key and any(key in existing_key for existing_key in existing_keys):
            skipped += 1
        else:
            retry_lines.append(line)

    # 3) 실제 재수집 대상 목록을 파일로 기록 (빈 파일인 경우 개행 미추가)
    content = '\n'.join(retry_lines) + ('\n' if retry_lines else '')
    OUT_PATH.write_text(content, encoding='utf-8')

    print(
        f'[DONE] 전체 타임아웃 대상: {skipped + len(retry_lines)}건 | '
        f'이미 저장됨(제외): {skipped}건 | 실제 재수집 대상: {len(retry_lines)}건'
    )
    print(f'[OUT] {OUT_PATH}')


if __name__ == '__main__':
    main()
