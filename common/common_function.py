"""Story Programming에서 여러 Runtime과 도구가 공유하는 공통 함수."""

from __future__ import annotations

import json
import re
from typing import Any

# =============================================================================
# Legacy application utilities consolidated from utils.py
# 20260829 | ChatGPT | common_function SSOT consolidation
# =============================================================================
import hashlib
import logging
import os
from datetime import datetime
from config import LOG_PATH, OUTPUT_PATH, REQUIRED_DIRS, STANDARD_DIRS, LOG_FORMAT, LOG_DATE_FORMAT


def load_rule_common_code_contract(
    common_database: Any,
    rule_code: str,
) -> dict[str, Any]:
    """활성 Rule Action의 ACTION_TYPE 공통코드 계약을 모두 읽는다."""
    rows = common_database.fetch_all(
        """
        SELECT r.rule_id,
               r.rule_code,
               a.rule_action_id,
               a.action_type_code,
               c.common_code_json
        FROM rl_rule r
        JOIN rl_rule_action a
          ON a.rule_id = r.rule_id
         AND a.status_code = 'ACTIVE'
         AND a.deleted_dt IS NULL
        JOIN cm_common_code c
          ON c.group_code = 'ACTION_TYPE'
         AND c.code = a.action_type_code
         AND c.status_code = 'ACTIVE'
         AND c.deleted_dt IS NULL
        WHERE r.rule_code = %s
          AND r.status_code = 'ACTIVE'
          AND r.deleted_dt IS NULL
        ORDER BY a.sort_no, a.rule_action_id
        """,
        (rule_code,),
    )
    if not rows:
        raise ValueError(f"Active Rule common-code contract not found: {rule_code}")

    actions: list[dict[str, Any]] = []
    for row in rows:
        try:
            contract = json.loads(row.get("common_code_json") or "")
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError(
                "ACTION_TYPE common_code_json must be valid JSON. "
                f"rule_code={rule_code}, action_type_code={row['action_type_code']}"
            ) from exc
        if not isinstance(contract, dict) or not contract:
            raise ValueError(
                "ACTION_TYPE common-code contract is empty. "
                f"rule_code={rule_code}, action_type_code={row['action_type_code']}"
            )
        actions.append({**dict(row), **contract})

    # Keep the historical first-contract mapping for existing callers and
    # expose every active Action in deterministic repository order.
    return {**actions[0], "actions": actions}



def validate_common_code_value(
    common_database: Any,
    group_code: str,
    code: str,
) -> str:
    """활성 공통코드 값인지 검증하고 정규화된 Code를 반환한다."""
    row = common_database.fetch_one(
        """
        SELECT code
        FROM cm_common_code
        WHERE group_code = %s
          AND code = %s
          AND status_code = 'ACTIVE'
          AND deleted_dt IS NULL
        """,
        (group_code, code),
    )
    if not row:
        raise ValueError(
            f"Active common code not found: group_code={group_code}, code={code}"
        )
    return str(row["code"])


def physical_name_to_english_name(physical_name: str) -> str:
    """snake_case 물리명을 사람이 읽는 표준 영문명으로 변환한다."""
    words = [word for word in re.split(r"_+", physical_name.strip()) if word]
    return " ".join(
        word.upper() if len(word) <= 2 else word.capitalize()
        for word in words
    )


def resolve_attribute_names(
    column_name: str,
    column_comment: str | None,
) -> tuple[str, str, str]:
    """물리 Column에서 한글명·영문명·물리명을 공통 방식으로 구성한다."""
    physical_name = column_name.strip()
    comment = (column_comment or "").strip()
    korean_name = re.split(r"[.。\n]", comment, maxsplit=1)[0].strip() or physical_name
    return korean_name, physical_name_to_english_name(physical_name), physical_name


def comment_review_status(current_comment: str | None, proposed_comment: str | None) -> str:
    """
    현재 COMMENT와 변경 제안 COMMENT가 같은지 판정한다.

    Args:
        current_comment: information_schema에서 읽은 현재 COMMENT.
        proposed_comment: 적용하려는 COMMENT.

    Returns:
        두 문구가 같으면 UNCHANGED, 다르면 REVIEW_REQUIRED.
    """
    return "UNCHANGED" if current_comment == proposed_comment else "REVIEW_REQUIRED"


def is_current_table_comment_preserved(
    current_comment: str | None,
    proposed_comment: str | None,
) -> bool:
    """
    제안 테이블 COMMENT가 현재 COMMENT 전체를 앞부분에 그대로 보존하는지 확인한다.

    테이블 COMMENT 변경은 기존 문구를 삭제·요약하지 않고 Runtime 설명을 뒤에
    추가해야 하므로, 승인 전 검토 단계에서 이 함수를 사용한다.
    """
    return (proposed_comment or "").startswith(current_comment or "")


def summarize_comment_review(
    column_rows: list[dict[str, Any]],
    table_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """
    COMMENT 검토 SQL의 컬럼·테이블 결과를 사람이 확인하기 쉬운 요약으로 만든다.

    Args:
        column_rows: 현재·제안 컬럼 COMMENT 비교 결과.
        table_rows: 현재·제안 테이블 COMMENT 비교 결과.

    Returns:
        변경 대상 컬럼·테이블 목록과 기존 테이블 COMMENT 보존 여부를 담은 사전.
    """
    changed_columns = [
        f"{row['table_name']}.{row['target_name']}"
        for row in column_rows
        if row.get("review_status") == "REVIEW_REQUIRED"
    ]
    changed_tables = [
        str(row["table_name"])
        for row in table_rows
        if row.get("review_status") == "REVIEW_REQUIRED"
    ]
    unpreserved_tables = [
        str(row["table_name"])
        for row in table_rows
        if row.get("preserved_current_comment_yn") not in (None, "Y")
    ]
    return {
        "changed_column_targets": changed_columns,
        "changed_column_count": len(changed_columns),
        "changed_table_targets": changed_tables,
        "changed_table_count": len(changed_tables),
        "unpreserved_table_targets": unpreserved_tables,
        "table_comment_preserved": not unpreserved_tables,
    }


def assert_column_comments_applied(column_rows: list[dict[str, Any]]) -> None:
    """
    COMMENT 적용 후 모든 대상 컬럼이 제안 문구와 일치하는지 강제 검증한다.

    하나라도 UNCHANGED가 아니면 예외를 발생시켜 적용 도구가 성공으로
    종료되지 않게 한다. 이 함수는 DB 변경 후 사후검증에만 사용한다.
    """
    pending = [
        f"{row['table_name']}.{row['target_name']}"
        for row in column_rows
        if row.get("review_status") != "UNCHANGED"
    ]
    if pending:
        raise RuntimeError(f"COMMENT post-verification failed: {', '.join(pending)}")


def normalize_required_text(value: object, field_name: str) -> str:
    """공통 Runtime 입력값을 공백 없이 정규화하고 필수 여부를 검증한다."""
    normalized_value = str(value or "").strip()
    if not normalized_value:
        raise ValueError(f"{field_name} is required.")
    return normalized_value



# ─────────────────────────────────────────────────────────────────────────────
# 📝 로거(기록기) 설정
# 초등학생 설명: AI가 한 일을 파일과 화면에 동시에 기록해요!
# ─────────────────────────────────────────────────────────────────────────────

# 로그 폴더 없으면 자동 생성
os.makedirs(LOG_PATH, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format=LOG_FORMAT,
    datefmt=LOG_DATE_FORMAT,
    handlers=[
        # 파일에 기록 (logs/app.log)
        logging.FileHandler(
            os.path.join(LOG_PATH, "app.log"),
            encoding="utf-8"
        ),
        # 터미널에도 출력
        logging.StreamHandler(),
    ],
)

# 전체 프로젝트에서 공용으로 쓰는 로거
# 사용법: from common.common_function import logger; logger.info("메시지")
logger = logging.getLogger("vm_7.16.4")


# ─────────────────────────────────────────────────────────────────────────────
# 📄 JSON 파일 읽기/쓰기
# 초등학생 설명: 파일에서 데이터를 꺼내오고 저장하는 함수예요!
# ─────────────────────────────────────────────────────────────────────────────

def load_json(path: str) -> Any:
    """
    JSON 파일 읽기

    초등학생 설명:
        파일에 저장된 데이터를 꺼내오는 함수예요.
        마치 서랍에서 물건을 꺼내는 것과 같아요.

    Args:
        path : 읽을 JSON 파일 경로

    Returns:
        파일 내용 (dict, list 등)

    Raises:
        FileNotFoundError : 파일이 없을 때
        json.JSONDecodeError : JSON 형식이 잘못됐을 때
    """
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: str, data: Any) -> None:
    """
    JSON 파일 저장

    초등학생 설명:
        데이터를 파일에 저장하는 함수예요.
        마치 서랍에 물건을 넣는 것과 같아요.
        폴더가 없으면 자동으로 만들어요.

    Args:
        path : 저장할 파일 경로 (폴더 없으면 자동 생성)
        data : 저장할 데이터 (dict, list 등)
    """
    # 저장할 폴더가 없으면 자동 생성
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        # ensure_ascii=False: 한글이 깨지지 않게 저장
        # indent=4: 들여쓰기 4칸으로 보기 좋게 저장
        json.dump(data, f, indent=4, ensure_ascii=False)


# ─────────────────────────────────────────────────────────────────────────────
# 📋 이벤트 로그 기록
# 초등학생 설명: 중요한 일이 일어나면 일기처럼 남겨요!
# ─────────────────────────────────────────────────────────────────────────────

def log_event(name: str, data: dict) -> None:
    """
    이벤트를 타임스탬프 JSON 파일로 기록

    초등학생 설명:
        "언제 어떤 일이 있었는지" 날짜/시간이 찍힌 일기처럼 저장해요.
        나중에 문제가 생기면 이 기록을 보고 원인을 찾을 수 있어요.

    파일명 형식: {name}_{YYYYMMDD_HHMMSS}.json
    예시: pipeline_7.16.4_20260616_143022.json

    Args:
        name : 이벤트 이름 (예: "pipeline_7.16.4", "cron_daily_retrain")
        data : 기록할 데이터 딕셔너리 (자동으로 logged_at 필드 추가됨)
    """
    ts   = get_ts_file()
    path = os.path.join(LOG_PATH, f"{name}_{ts}.json")

    # logged_at 자동 추가
    data["logged_at"] = ts
    save_json(path, data)
    logger.info(f"📝 이벤트 기록: {name}")


# ─────────────────────────────────────────────────────────────────────────────
# ⏰ 타임스탬프 (시간 문자열) 생성
# 초등학생 설명: "지금 몇 시야?" 알려주는 함수예요!
# ─────────────────────────────────────────────────────────────────────────────

def get_timestamp() -> str:
    """
    읽기 좋은 형식의 현재 시각 반환

    초등학생 설명:
        "2026-06-16 14:30:22" 처럼 사람이 읽기 편한 형식으로 알려줘요.

    Returns:
        "YYYY-MM-DD HH:MM:SS" 형식의 문자열
    """
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_ts_file() -> str:
    """
    파일 이름에 쓸 수 있는 타임스탬프 반환

    초등학생 설명:
        파일 이름에는 ":" 같은 특수문자를 쓸 수 없어서,
        "20260616_143022" 처럼 숫자와 언더바만 써요.

    Returns:
        "YYYYMMDD_HHMMSS_ffffff" 형식의 문자열 (파일명에 안전하고 충돌 방지)
    """
    return datetime.now().strftime("%Y%m%d_%H%M%S_%f")


# ─────────────────────────────────────────────────────────────────────────────
# 📁 폴더 자동 생성
# 초등학생 설명: 필요한 방들을 미리 만들어두는 함수예요!
# ─────────────────────────────────────────────────────────────────────────────

def ensure_dirs() -> None:
    """
    config.py의 REQUIRED_DIRS 목록에 있는 폴더 전부 자동 생성

    초등학생 설명:
        집을 짓기 전에 방들을 먼저 만들어두는 것과 같아요.
        이미 있는 폴더는 그냥 넘어가요 (exist_ok=True).

    생성 대상:
        config.py의 REQUIRED_DIRS 목록 참고
        (logs, outputs, outputs/charts, outputs/reports, models, data, uploads 등)
    """
    all_dirs = list(REQUIRED_DIRS) + [str(d) for d in STANDARD_DIRS]

    for d in all_dirs:
        os.makedirs(d, exist_ok=True)

    logger.info(f"📁 폴더 초기화 완료 ({len(all_dirs)}개)")


# ─────────────────────────────────────────────────────────────────────────────
# 📄 CSV 인코딩 자동감지 읽기
# 초등학생 설명: 한글 깨짐 없이 CSV를 읽는 함수예요!
# ─────────────────────────────────────────────────────────────────────────────

def read_csv_safe(path: str):
    """
    인코딩 자동감지 CSV 읽기 (한글 깨짐 방지)

    초등학생 설명:
        한글 책을 읽으려면 알맞은 안경을 써야 하듯이,
        CSV 파일도 알맞은 인코딩 방식으로 읽어야 해요.
        여러 방식을 자동으로 시도해서 가장 잘 맞는 걸 골라요!

    시도 순서:
        1. utf-8       (표준 유니코드)
        2. utf-8-sig   (BOM 포함 UTF-8, 엑셀 저장 시 자주 생김)
        3. cp949       (Windows 한글)
        4. euc-kr      (구형 한글)

    Args:
        path : 읽을 CSV 파일 경로

    Returns:
        pandas DataFrame

    Raises:
        ValueError : 4가지 방식 모두 실패 시
    """
    import pandas as pd

    for enc in ["utf-8", "utf-8-sig", "cp949", "euc-kr"]:
        try:
            df = pd.read_csv(path, encoding=enc)
            logger.info(f"📄 CSV 읽기 성공 [{enc}]: {os.path.basename(path)}")
            return df
        except (UnicodeDecodeError, Exception):
            # 이 인코딩으로 안 되면 다음 방식 시도
            continue

    # 4가지 모두 실패
    raise ValueError(
        f"CSV 인코딩 자동감지 실패: {path}\n"
        f"직접 인코딩을 지정하거나 파일을 UTF-8로 변환해주세요."
    )


# ─────────────────────────────────────────────────────────────────────────────
# 🔑 파일 MD5 해시 계산
# 초등학생 설명: 파일에 고유 번호를 붙여서 같은 파일인지 확인해요!
# ─────────────────────────────────────────────────────────────────────────────

def file_hash(path: str) -> str:
    """
    파일의 MD5 해시값 계산

    초등학생 설명:
        모든 파일에 고유한 지문(해시)을 만들어요.
        같은 파일이면 항상 같은 지문이 나와요!
        파일이 바뀌었는지 확인할 때 쓰여요.

    Args:
        path : 해시를 계산할 파일 경로

    Returns:
        32자리 16진수 문자열 (예: "5d41402abc4b2a76b9719d911017c592")

    사용 예시:
        h1 = file_hash("data/old.csv")
        h2 = file_hash("data/new.csv")
        if h1 == h2:
            print("같은 파일이에요!")
    """
    h = hashlib.md5()
    with open(path, "rb") as f:
        # 8KB씩 읽어서 처리 (큰 파일도 메모리 절약)
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()


# ─────────────────────────────────────────────────────────────────────────────
# 📦 중첩 딕셔너리 평탄화
# 초등학생 설명: 서랍 안의 서랍에 있는 걸 꺼내서 한 줄로 늘어놓아요!
# ─────────────────────────────────────────────────────────────────────────────

def flatten_dict(d: dict, parent: str = "", sep: str = ".") -> dict:
    """
    중첩 딕셔너리를 1단계 평탄화

    초등학생 설명:
        {"a": {"b": 1}} → {"a.b": 1}
        처럼 안쪽에 있는 것들을 꺼내서 납작하게 만들어요!

    Args:
        d      : 평탄화할 딕셔너리
        parent : 부모 키 (재귀 호출용, 직접 설정 불필요)
        sep    : 키 구분자 (기본값: ".")

    Returns:
        평탄화된 딕셔너리

    사용 예시:
        flatten_dict({"a": {"b": 1, "c": 2}, "d": 3})
        # 결과: {"a.b": 1, "a.c": 2, "d": 3}
    """
    items = []
    for k, v in d.items():
        # 부모 키가 있으면 "부모.자식" 형태로 연결
        new_key = f"{parent}{sep}{k}" if parent else k
        if isinstance(v, dict):
            # 중첩 딕셔너리면 재귀 호출
            items.extend(flatten_dict(v, new_key, sep).items())
        else:
            items.append((new_key, v))
    return dict(items)


# ─────────────────────────────────────────────────────────────────────────────
# 📊 엑셀(xlsx/xls) 파일 읽기 (🆕 7.16.4)
# 초등학생 설명: 엑셀 파일도 CSV처럼 읽을 수 있어요!
# ─────────────────────────────────────────────────────────────────────────────

def read_excel_safe(path: str, sheet_name=0):
    """
    엑셀 파일 안전하게 읽기 (xlsx/xls 모두 지원)
    초등학생 설명: 엑셀 파일을 열어서 데이터를 꺼내요.

    지원 엔진:
        .xlsx → openpyxl (최신 엑셀)
        .xls  → xlrd 또는 openpyxl (구형 엑셀)
    """
    import pandas as pd
    ext = os.path.splitext(path)[1].lower()

    # 엔진 순서대로 시도
    engines = []
    if ext == '.xls':
        engines = ['xlrd', 'openpyxl']   # 구형은 xlrd 먼저
    else:
        engines = ['openpyxl', 'xlrd']   # 신형은 openpyxl 먼저

    last_err = None
    for engine in engines:
        try:
            df = pd.read_excel(path, sheet_name=sheet_name, engine=engine)
            logger.info(f"📊 엑셀 읽기 성공 [{engine}]: {os.path.basename(path)}")
            return df
        except ImportError:
            continue   # 라이브러리 없으면 다음 엔진 시도
        except Exception as e:
            last_err = e
            continue

    # 모든 엔진 실패 시 CSV로 시도 (마지막 수단)
    try:
        df = pd.read_csv(path, encoding='utf-8-sig')
        logger.warning(f"⚠️ 엑셀 읽기 실패 → CSV로 대체 읽기 성공")
        return df
    except Exception:
        raise ValueError(
            f"엑셀 파일 읽기 실패: {last_err} / 해결: pip3 install openpyxl"
        )


def get_excel_sheets(path: str) -> list:
    """
    엑셀 파일의 시트 목록 반환
    초등학생 설명: 엑셀 파일에 탭이 몇 개 있는지 알려줘요!
    """
    import pandas as pd
    ext = os.path.splitext(path)[1].lower()
    engines = ['openpyxl', 'xlrd'] if ext != '.xls' else ['xlrd', 'openpyxl']

    for engine in engines:
        try:
            xl = pd.ExcelFile(path, engine=engine)
            return xl.sheet_names
        except (ImportError, Exception):
            continue
    logger.warning(f"⚠️ 시트 목록 조회 실패")
    return []


def read_file_auto(path: str, sheet_name=0):
    """
    파일 확장자 보고 CSV/엑셀 자동 선택해서 읽기
    초등학생 설명: 파일 종류를 보고 알맞은 방법으로 자동으로 열어요!

    지원 형식:
        .csv          → CSV 읽기 (인코딩 자동감지)
        .xlsx / .xls  → 엑셀 읽기
        .tsv          → 탭 구분 CSV

    Returns:
        pandas DataFrame
    """
    import pandas as pd
    ext = os.path.splitext(path)[1].lower()

    if ext in ['.xlsx', '.xls']:
        return read_excel_safe(path, sheet_name)
    elif ext == '.tsv':
        for enc in ["utf-8", "utf-8-sig", "cp949", "euc-kr"]:
            try:
                df = pd.read_csv(path, sep='\t', encoding=enc)
                logger.info(f"📄 TSV 읽기 성공 [{enc}]: {os.path.basename(path)}")
                return df
            except Exception:
                continue
        raise ValueError(f"TSV 읽기 실패: {path}")
    else:
        return read_csv_safe(path)


# =============================================================================
# 공개 문서 수집 공통 기능 (2026-10-25, 사용자 지침 4)
# - public_document_catalog_collector.py 안에 있던 함수를 공통 모듈로 옮겼다.
# - 다른 수집기(AIA·현대해상 등)도 같은 검증 규칙을 쓰도록 한 곳에 둔다.
# =============================================================================
from datetime import timedelta as _timedelta, timezone as _timezone  # 상단 import 구역을 건드리지 않기 위해 여기서 가져옴

_KST = _timezone(_timedelta(hours=9))  # 한국 표준시(UTC+9)


def now_kst_iso() -> str:
    """현재 시각을 KST ISO 문자열(초 단위, +09:00)로 돌려준다.

    용도: 실행 증빙·상태 파일의 시각 기록(로그·저장 타임스탬프는 KST 사용 규칙).
    주의: 기존 get_timestamp()는 서버 로컬시간·사람용 형식이라 증빙용으로 이 함수를 쓴다.
    """
    return datetime.now(_KST).isoformat(timespec="seconds")


def write_json_atomic(path: Any, value: Any) -> None:
    """JSON을 임시 파일에 쓴 뒤 교체해, 상태 파일이 반쯤 쓰인 채 남지 않게 한다.

    입력: path(대상 파일 경로), value(JSON 직렬화 가능한 값, 한글은 그대로 저장)
    주의: 같은 폴더에 pid·시각이 붙은 임시 파일을 만들고 os.replace로 원자적으로 바꾼다.
          실패하면 임시 파일을 지우고 예외를 그대로 올린다.
    """
    from pathlib import Path
    import time as _time

    target = Path(path)
    temp = target.with_name(f"{target.name}.{os.getpid()}_{_time.time_ns()}.tmp")
    try:
        temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, target)
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def validate_safe_pdf_filename(name: Any) -> str:
    """서버가 준 파일명을 로컬 저장명으로 쓰기 전에 경로 이탈·비PDF를 거부한다.

    거부: 문자열이 아님, 빈 값, 200자 초과, '/', '\\', NUL, '..' 포함, '.'로 시작, .pdf가 아님.
    반환: 검증을 통과한 원래 파일명(변형하지 않음).
    """
    if not isinstance(name, str) or not name or len(name) > 200:
        raise ValueError("empty or invalid file name")
    if "/" in name or "\\" in name or "\x00" in name or ".." in name or name.startswith("."):
        raise ValueError("unsafe file name")
    if not name.lower().endswith(".pdf"):
        raise ValueError("only PDF files are collected")
    return name


def inspect_pdf_file(path: Any) -> dict[str, Any]:
    """PDF 헤더(%PDF-)·끝 표시(%%EOF)·크기·SHA256을 확인한다.

    목적: 차단 HTML이나 잘린 파일을 다운로드 성공으로 세지 않기 위함.
    반환: {"bytes": 파일 크기, "sha256": 16진 해시}
    주의: 내용(약관 문장)의 의미 검증은 하지 않는다. 16바이트 미만은 PDF로 보지 않는다.
    """
    from pathlib import Path

    target = Path(path)
    size = target.stat().st_size
    if size < 16:
        raise ValueError("file too small to be a PDF")
    digest = hashlib.sha256()
    with target.open("rb") as stream:
        head = stream.read(1024)
        digest.update(head)
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        stream.seek(max(0, size - 4096))
        tail = stream.read()
    if not head.startswith(b"%PDF-") or b"%%EOF" not in tail:
        raise ValueError("not a complete PDF (header/EOF)")
    return {"bytes": size, "sha256": digest.hexdigest()}


# =============================================================================
# Tavily 웹 검색 공통 함수
# 20261025 | 요청: LuckyBoys | 작성: Claude | "Tavily 툴로 웹 검색", "공통 함수로 만드세요"
#   사용처: 수집 온보딩(공시실 시작 URL 탐색), 페르소나 수리 체인의 web_search 도구.
#   설정: 루트 config.SPS_WEB_SEARCH (일반 지침 4). 키 값은 읽거나 출력하지 않는다(환경변수 존재만 확인).
# =============================================================================
class WebSearchUnavailable(RuntimeError):
    """웹 검색을 쓸 수 없음(키 없음·패키지 없음·호출 실패). 호출자는 실패로 보고하고 추측 URL을 만들지 않는다."""


def _tavily_search(query: str, max_results: int) -> Any:
    """Tavily 실제 호출. langchain_tavily.TavilySearch가 환경변수에서 키를 직접 읽는다.

    입력: 검사가 끝난 검색어, 결과 수 / 출력: Tavily 원 응답({"results": [...]} 형태)
    주의: 예외 메시지에는 키가 섞일 수 있으므로 예외 '종류 이름'만 남긴다.
    """
    import config  # 지연 import: 테스트가 search_fn을 주입할 때는 실제 설정·패키지가 필요 없다

    env_name = config.SPS_WEB_SEARCH["api_key_env"]
    if not os.getenv(env_name):
        raise WebSearchUnavailable(f"{env_name} 환경변수가 없습니다")
    try:
        from langchain_tavily import TavilySearch
    except ImportError as error:
        raise WebSearchUnavailable("langchain_tavily 패키지가 설치되어 있지 않습니다") from error
    try:
        return TavilySearch(max_results=max_results).invoke({"query": query})
    except Exception as error:  # noqa: BLE001 - 네트워크·인증 실패를 '검색 불가'로 통일(숨기지 않고 종류는 남김)
        raise WebSearchUnavailable(f"Tavily 호출 실패: {type(error).__name__}") from error


def web_search(query: Any, max_results: int | None = None, search_fn: Any = None) -> list[dict[str, str]]:
    """웹을 검색해 [{"title", "url", "content"}] 목록을 돌려준다(Tavily).

    입력: query(검색어), max_results(없으면 config 기본값, config 상한을 넘지 않음),
          search_fn(테스트용 대역: (query, max_results) → 원 응답. 없으면 Tavily 실제 호출)
    출력: http(s) 주소만, 같은 URL은 한 번만, 상한까지 자른 목록(검색 순서 유지)
    예외: ValueError(잘못된 검색어·결과 수), WebSearchUnavailable(키·패키지·호출 문제)
    """
    import config
    from urllib.parse import urlsplit

    settings = config.SPS_WEB_SEARCH
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be non-empty text")
    if len(query) > int(settings["max_query_chars"]):
        raise ValueError(f"query must be at most {settings['max_query_chars']} chars")
    limit = int(settings["max_results"]) if max_results is None else max_results
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("max_results must be a positive integer")
    limit = min(limit, int(settings["max_results_cap"]))

    raw = (search_fn or _tavily_search)(query.strip(), limit)
    if isinstance(raw, str):              # 일부 Tavily 래퍼는 JSON 문자열을 돌려준다
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            raw = []
    items = raw.get("results") if isinstance(raw, dict) else raw
    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or url in seen:
            continue
        parts = urlsplit(url)
        if parts.scheme not in {"http", "https"} or not parts.hostname:
            continue                      # javascript:·상대 주소 등은 버린다
        seen.add(url)
        results.append({"title": str(item.get("title") or ""), "url": url,
                        "content": str(item.get("content") or "")[:1000]})
        if len(results) >= limit:
            break
    return results


def resolve_project_source_file(
    project_root: Any,
    path: Any,
    *,
    allowed_paths: Any = None,
    allowed_suffixes: Any = None,
):
    """프로젝트 안의 기존 소스 파일 하나를 안전하게 해석한다.

    목적: PARTNER의 검색·읽기 도구가 절대 경로, 경로 이탈, 심볼릭 링크를
    따라 프로젝트 밖 파일을 읽지 않도록 공통 경계 검사를 제공한다.
    입력: 프로젝트 루트, 프로젝트 상대 경로, 선택적 정확 경로 허용 목록과 확장자 목록.
    출력: (정규화된 프로젝트 상대 POSIX 경로, 해석된 Path).
    주의: 이 함수는 파일을 쓰지 않으며, 허용 목록은 쓰기 승인이나 패치 검증을 대신하지 않는다.
    """
    from pathlib import Path, PurePosixPath

    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must be a non-empty project-relative file path")
    normalized = path.strip().replace("\\", "/")
    relative = PurePosixPath(normalized)
    if relative.is_absolute() or ".." in relative.parts or not normalized:
        raise ValueError("path must stay inside the project")
    normalized = relative.as_posix()

    if allowed_paths is not None:
        if not isinstance(allowed_paths, (list, tuple, set, frozenset)):
            raise ValueError("allowed_paths must be a collection of project-relative paths")
        allowed = {
            PurePosixPath(item.strip().replace("\\", "/")).as_posix()
            for item in allowed_paths
            if isinstance(item, str) and item.strip()
        }
        if normalized not in allowed:
            raise ValueError("path is outside the exact source allowlist")

    root = Path(project_root).resolve()
    candidate = root.joinpath(*relative.parts)
    resolved = candidate.resolve()
    if candidate.is_symlink() or resolved != candidate or root not in resolved.parents:
        raise ValueError("path must not escape the project or pass through a symlink")
    if not resolved.is_file():
        raise ValueError("path must identify an existing project file")
    if allowed_suffixes is not None:
        suffixes = {str(item).lower() for item in allowed_suffixes}
        if resolved.suffix.lower() not in suffixes:
            raise ValueError("path suffix is not allowed")
    return normalized, resolved


def _validate_ollama_url(url: Any) -> str:
    """Ollama 주소 형식 검사: http(s)://호스트[:포트] 만 허용하고 끝의 '/'를 없앤다."""
    from urllib.parse import urlsplit

    if not isinstance(url, str) or not url.strip():
        raise ValueError(f"ollama url must be non-empty text, got {url!r}")
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"ollama url must look like http://host:port, got {url!r}")
    return url.strip().rstrip("/")


def _probe_ollama_version(url: str, timeout: float) -> None:
    """GET <url>/api/version 이 200과 version 필드를 돌려주면 정상. 아니면 예외를 올린다(읽기 전용)."""
    import urllib.request

    with urllib.request.urlopen(url + "/api/version", timeout=timeout) as response:
        if response.status != 200 or "version" not in json.loads(response.read().decode("utf-8")):
            raise ConnectionError(f"unexpected /api/version response from {url}")


def resolve_ollama_base_url(pinned: Any, candidates: Any, timeout_seconds: Any,
                            probe_fn: Any = None) -> dict[str, Any]:
    """PARTNER가 붙을 Ollama 주소를 정한다(2026-11-01 LuckyBoys 선택 ①: 자동 선택).

    입력:
      pinned          : 수동 고정 주소. 빈 문자열이면 자동 선택(config.SPS_SOURCE_PARTNER_OLLAMA_BASE_URL)
      candidates      : 자동 선택 후보(앞쪽 우선, config.SPS_SOURCE_PARTNER_OLLAMA_CANDIDATES)
      timeout_seconds : 후보 하나 확인 대기 시간(초, config.SPS_SOURCE_PARTNER_OLLAMA_PROBE_TIMEOUT_SECONDS)
      probe_fn        : 테스트용 대역 (url, timeout) → 실패 시 예외. 없으면 /api/version 실제 호출
    출력: {"base_url": 선택 주소, "mode": "pinned"|"auto", "tried": [{"url","ok","error"}...]}
    예외: ValueError(입력 형식 오류 — 네트워크를 건드리기 전에 거부), RuntimeError(후보 전부 응답 없음, 시도 내역 포함)
    주의: 꺼진 GPU 서버에서 오래 멈추지 않도록 timeout을 짧게 둔다. 확인은 읽기 전용 GET 한 번뿐이다.
    """
    import math

    # 수동 고정: 형식만 확인하고 그대로 쓴다(확인 호출 없음 — 사용자가 고른 주소를 존중).
    if not (isinstance(pinned, str) and not pinned.strip()):
        return {"base_url": _validate_ollama_url(pinned), "mode": "pinned", "tried": []}

    # 문자열 하나를 후보 목록으로 착각하지 않도록 list/tuple만 받는다.
    if not isinstance(candidates, (list, tuple)) or not candidates:
        raise ValueError("candidates must be a non-empty list of ollama urls")
    urls = [_validate_ollama_url(item) for item in candidates]
    # bool은 int의 하위형이라 따로 막는다. 문자열 숫자도 받지 않는다(설정 오타 조기 발견).
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) \
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError(f"timeout_seconds must be a finite number > 0, got {timeout_seconds!r}")

    probe = probe_fn or _probe_ollama_version
    tried: list[dict[str, Any]] = []
    for url in urls:
        try:
            probe(url, float(timeout_seconds))
        except Exception as error:  # noqa: BLE001 - 연결 거부·시간 초과·응답 이상을 모두 '이 후보 불가'로 처리
            tried.append({"url": url, "ok": False, "error": f"{type(error).__name__}: {str(error)[:200]}"})
            continue
        tried.append({"url": url, "ok": True, "error": ""})
        return {"base_url": url, "mode": "auto", "tried": tried}
    raise RuntimeError("no ollama candidate responded: " + json.dumps(tried, ensure_ascii=False))


def list_ollama_models(url: Any, timeout_seconds: Any) -> list[str]:
    """Ollama에 받아 둔 모델 이름 목록(GET <url>/api/tags, 읽기 전용) (2026-11-21, LuckyBoys 선택 1안).

    용도: 스스로 고치는 앱이 리뷰 전에 '설정한 모델이 그 Ollama에 있는지' 확인한다
          (예: gemma4:12b는 AI 서버에만 있고 노트북에는 없다).
    잘못된 입력(주소 형식·대기 시간이 0 이하·bool·숫자 아님)은 네트워크를 건드리기 전에 ValueError.
    연결 실패·응답 이상은 예외를 그대로 올린다(호출자가 이유로 보고).
    """
    import math
    import urllib.request

    base = _validate_ollama_url(url)
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, (int, float)) \
            or not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError(f"timeout_seconds must be a finite number > 0, got {timeout_seconds!r}")
    with urllib.request.urlopen(base + "/api/tags", timeout=float(timeout_seconds)) as response:
        if response.status != 200:
            raise ConnectionError(f"unexpected /api/tags status {response.status} from {base}")
        body = json.loads(response.read().decode("utf-8"))
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        raise ConnectionError(f"unexpected /api/tags response from {base}")
    # 이름은 "name"(신버전) 또는 "model" 필드에 있다. 없는 항목은 건너뛴다.
    return [str(item.get("name") or item.get("model")) for item in models
            if isinstance(item, dict) and (item.get("name") or item.get("model"))]


# =============================================================================
# 2026-11-14 (LuckyBoys 요청): LLM 크레딧 부족(402)·키 오류(401)는 바로 멈추고 보고
# 배경: Gemini 402 "prepayment credits are depleted"를 '잠시 후 다시 시도'로 처리해
#       리뷰 한 번에 402 호출이 8번 반복됐고, 자가 수정 앱은 같은 라운드를 또 시도했다.
# =============================================================================
def fatal_provider_error_reason(error_text: str) -> str | None:
    """LLM 오류 문장이 '다시 불러도 소용없는 오류'인지 판정해 보고용 이유를 돌려준다.

    - 판정표: config.MULTI_PERSONA_FATAL_PROVIDER_ERRORS (키를 소문자로 비교, 설정 순서대로 첫 일치)
    - 치명적이 아니면(429 일시 오류, 일반 문장) None
    - 문자열이 아닌 입력은 ValueError (bytes·None을 조용히 '정상'으로 넘기지 않음)
    """
    if not isinstance(error_text, str):
        raise ValueError(f"error_text must be str, got {type(error_text).__name__}")
    import config as _config  # 테스트에서 설정을 바꿔도 반영되게 호출 시점에 읽는다
    lowered = error_text.lower()
    for pattern, reason in _config.MULTI_PERSONA_FATAL_PROVIDER_ERRORS.items():
        if pattern.lower() in lowered:
            return reason
    return None


def stop_on_fatal_provider_error(error_text: str, node_name: str) -> None:
    """치명적 공급자 오류이면 표시 줄을 출력하고 프로세스를 끝낸다(SystemExit). 아니면 None.

    표시 줄: "<MULTI_PERSONA_FATAL_PROVIDER_MARKER> <이유> — 리뷰를 멈춥니다. 노드=<node_name> 원문=<앞 300자>"
    종료 코드: config.MULTI_PERSONA_FATAL_PROVIDER_EXIT_CODE
    SystemExit는 Exception이 아니어서 LangGraph 노드의 일반 except에 잡히지 않고 그래프 전체를 멈춘다.
    """
    reason = fatal_provider_error_reason(error_text)
    if reason is None:
        return None
    import config as _config
    print(f"{_config.MULTI_PERSONA_FATAL_PROVIDER_MARKER} {reason} — 리뷰를 멈춥니다. "
          f"노드={node_name} 원문={' '.join(error_text.split())[:300]}", flush=True)
    raise SystemExit(int(_config.MULTI_PERSONA_FATAL_PROVIDER_EXIT_CODE))


# =============================================================================
# Telegram 발송 공통 유틸리티 (crontab/main.py 등 공용)
# =============================================================================
def send_telegram_message(
    text: str,
    bot_token: str | None = None,
    chat_id: str | int | None = None,
    timeout: int = 15,
    max_length: int = 4000,
) -> dict[str, Any]:
    """Telegram Bot API로 텍스트 메시지를 발송하고 응답 dict를 반환한다."""
    import urllib.error
    import urllib.request

    token = (
        bot_token
        if bot_token is not None
        else os.getenv("TELEGRAM_BOT_TOKEN")
    )
    raw_chat_id = (
        str(chat_id)
        if chat_id is not None
        else os.getenv("TELEGRAM_CHAT_ID")
    )
    clean_token = (token or "").strip().strip('"').strip("'")
    clean_chat_id = (raw_chat_id or "").strip().strip('"').strip("'")
    if not clean_token or not clean_chat_id:
        raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be configured.")

    safe_chat_id: int | str = (
        int(clean_chat_id) if clean_chat_id.lstrip("-").isdigit() else clean_chat_id
    )
    safe_text = (text or "(요약 내용 없음)")[:max_length]
    url = f"https://api.telegram.org/bot{clean_token}/sendMessage"
    body = json.dumps({"chat_id": safe_chat_id, "text": safe_text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc


# =============================================================================
# 공개 문서 수집·RAG 동기화 일반화 공통 함수 (2026-12-10)
# - config.py에 기관별 정적 목록을 계속 늘리지 않고, 프로파일·출력 디렉터리에서
#   런타임에 동적으로 수집 소스를 탐색하고 검증된 식별자로 수집·동기화를 위임한다.
# =============================================================================
_SAFE_IDENTIFIER_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_PUBLIC_DOCUMENT_SALE_STATUSES = frozenset({"all", "selling", "discontinued"})
_PUBLIC_DOCUMENT_TYPES = frozenset({"all", "terms"})


def normalize_safe_identifier(
    value: Any,
    field_name: str = "identifier",
    *,
    max_length: int = 64,
) -> str:
    """경로 이탈·명령 주입을 막기 위해 식별자(소스 키·컬렉션명 등)를 소문자 슬러그로 검증한다.

    목적: 오케스트레이터 도구와 공통 수집·RAG 함수가 외부 입력을 경로·인자로 쓰기 전에
          영소문자·숫자·밑줄·하이픈 조합만 허용하도록 단일 경계 검사를 제공한다.
    입력: value(원본 문자열), field_name(오류 메시지용 필드명), max_length(최대 길이)
    출력: 공백 제거 및 소문자 정규화를 마친 안전한 식별자 문자열
    주의: 빈 값, 경로 구분자('/', '\\\\', '..'), NUL, 허용 외 문자는 즉시 ValueError를 발생시킨다.
    """
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a non-empty string")
    normalized = value.strip().lower()
    if not normalized or len(normalized) > max_length:
        raise ValueError(f"{field_name} must be 1..{max_length} characters")
    if not _SAFE_IDENTIFIER_PATTERN.match(normalized):
        raise ValueError(
            f"{field_name} must match [a-z0-9][a-z0-9_-]*, got {value!r}"
        )
    return normalized


def list_public_document_sources(
    *,
    profile_dir: Any = None,
    crawler_output_dir: Any = None,
) -> dict[str, list[str]]:
    """정적 기관 목록 없이 프로파일·수집 출력 디렉터리에서 사용 가능한 공개 문서 소스를 동적 탐색한다.

    목적: 기관이 늘어나도 config.py에 고정 목록을 추가하지 않고 파일시스템 기준으로
          등록된 프로파일(*.json)과 기존 수집 출력 폴더를 즉시 조회하기 위함.
    입력: profile_dir(선택, 미지정 시 config.PUBLIC_DOCUMENT_COLLECTOR['profile_dir']),
          crawler_output_dir(선택, 미지정 시 BASE_DIR/crawler/multi/output)
    출력: {"profiles": [...], "crawler_outputs": [...]} (안전한 식별자만 정렬 반환)
    주의: 읽기 전용 함수이며 디렉터리가 없어도 빈 목록으로 안전하게 반환한다.
    """
    from pathlib import Path
    import config as _config

    profile_root = (
        Path(profile_dir)
        if profile_dir is not None
        else Path(_config.PUBLIC_DOCUMENT_COLLECTOR["profile_dir"])
    )
    output_root = (
        Path(crawler_output_dir)
        if crawler_output_dir is not None
        else Path(_config.BASE_DIR) / "crawler" / "multi" / "output"
    )

    profiles: list[str] = []
    if profile_root.is_dir():
        for path in sorted(profile_root.glob("*.json")):
            if path.is_file():
                try:
                    profiles.append(normalize_safe_identifier(path.stem, "profile"))
                except ValueError:
                    continue

    crawler_outputs: list[str] = []
    if output_root.is_dir():
        for path in sorted(output_root.iterdir()):
            if path.is_dir():
                try:
                    crawler_outputs.append(normalize_safe_identifier(path.name, "source_key"))
                except ValueError:
                    continue

    return {"profiles": sorted(set(profiles)), "crawler_outputs": sorted(set(crawler_outputs))}


def collect_public_documents(
    source_key: Any,
    *,
    limit: int = 0,
    download: bool = True,
    sale_status: str = "all",
    doc_types: str = "all",
    crawler_fn: Any = None,
) -> dict[str, Any]:
    """기관명 하드코딩 없이 지정된 source_key의 공개 문서 수집기를 실행하고 표준 요약을 반환한다.

    목적: 오케스트레이터와 배치 스크립트가 특정 기관 구현에 묶이지 않고 동일한 검증 규칙과
          반환 형식으로 구조화 공개 문서를 수집하도록 한다.
    입력: source_key(수집 소스 식별자), limit(0이면 전체, 양수면 상한), download(PDF 저장 여부),
          sale_status('all'|'selling'|'discontinued'), doc_types('all'|'terms'),
          crawler_fn(테스트 주입용 실행 함수)
    출력: {"source_key", "collected_at", "limit", "download", "sale_status", "doc_types", "result"}
    주의: 잘못된 식별자·음수 limit·미지원 옵션은 실행 전에 ValueError로 차단한다.
    """
    key = normalize_safe_identifier(source_key, "source_key")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be a non-negative integer")
    if not isinstance(download, bool):
        raise ValueError("download must be a boolean")
    if sale_status not in _PUBLIC_DOCUMENT_SALE_STATUSES:
        raise ValueError(f"sale_status must be one of {sorted(_PUBLIC_DOCUMENT_SALE_STATUSES)}")
    if doc_types not in _PUBLIC_DOCUMENT_TYPES:
        raise ValueError(f"doc_types must be one of {sorted(_PUBLIC_DOCUMENT_TYPES)}")

    runner = crawler_fn
    if runner is None:
        from crawler.multi.run_insurer_crawler import run_crawler

        runner = run_crawler

    result = runner(
        targets=key,
        limit=limit,
        download=download,
        sale_status=sale_status,
        doc_types=doc_types,
    )
    return {
        "source_key": key,
        "collected_at": now_kst_iso(),
        "limit": limit,
        "download": download,
        "sale_status": sale_status,
        "doc_types": doc_types,
        "result": result,
    }


def sync_public_documents_to_rag(
    source_key: Any,
    *,
    collection: str | None = None,
    dry_run: bool = False,
    rebuild_index: bool = True,
    source_dir: Any = None,
    rag_root: Any = None,
    sync_fn: Any = None,
) -> dict[str, Any]:
    """수집된 공개 문서 PDF를 검증·분류하여 지정된 RAG 컬렉션 디렉터리에 동기화하고 인덱스를 갱신한다.

    목적: 수집 완료 문서를 공통 검증(%PDF-/%%EOF) 후 RAG 저장소 및 벡터 인덱스에 반영한다.
    입력: source_key(수집 소스 식별자), collection(미지정 시 config.PUBLIC_DOCUMENT_COLLECTOR['output_subdir']),
          dry_run(True면 복사·인덱스 생성 없이 사전 검증만 수행), rebuild_index(벡터 인덱스 재구축 여부),
          source_dir/rag_root/sync_fn(테스트 주입용)
    출력: {"source_key", "collection", "dry_run", "rebuild_index", "synced_at", "result"}
    주의: 원본 수집 폴더는 수정·삭제하지 않고, rag_root 지정 경로로만 복사·매니페스트를 기록한다.
    """
    from pathlib import Path
    import config as _config

    key = normalize_safe_identifier(source_key, "source_key")
    default_collection = str(_config.PUBLIC_DOCUMENT_COLLECTOR.get("output_subdir") or "insurance_docs")
    collection_key = normalize_safe_identifier(
        collection if (isinstance(collection, str) and collection.strip()) else default_collection,
        "collection",
    )
    if not isinstance(dry_run, bool):
        raise ValueError("dry_run must be a boolean")
    if not isinstance(rebuild_index, bool):
        raise ValueError("rebuild_index must be a boolean")

    target_rag_root = (
        Path(rag_root)
        if rag_root is not None
        else Path(_config.OUTPUT_PATH) / collection_key / key
    )
    syncer = sync_fn
    if syncer is None:
        from crawler.multi.run_insurer_crawler import sync_terms_to_rag

        syncer = sync_terms_to_rag

    result = syncer(
        insurer=key,
        dry_run=dry_run,
        source_dir=Path(source_dir) if source_dir is not None else None,
        rag_root=target_rag_root,
        rebuild_faiss=rebuild_index,
    )
    return {
        "source_key": key,
        "collection": collection_key,
        "dry_run": dry_run,
        "rebuild_index": rebuild_index,
        "synced_at": now_kst_iso(),
        "result": result,
    }
