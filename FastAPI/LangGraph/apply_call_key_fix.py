"""한 주소 API(RPC 형태) 구분 수정 적용기: 응답을 '주소 + 요청 본문'으로 구분 (LuckyBoys 2026-11-16).

실측: chain=['/json.smart', '/json.smart']; clicked_lists=1 → 분류·상품·문서 목록이 같은 주소라 주소만으로
'이미 누른 목록'·'공통 데이터'를 판정하면 서로 다른 목록을 같은 것으로 본다. 사이트 이름 없는 일반 규칙.
동작: 표준입력 'apply' 가 아니면 dry-run(원문 1회 존재 검사만). apply 면 백업 → 치환 → 컴파일 검사 → 실패 시 원복.
"""
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "harness/backups/autodiscover_call_key"
TARGET = "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"

KEY_OLD = "\n\ndef content_calls(calls: Any, page_marks: Any) -> list[dict]:\n"
KEY_NEW = '''

def call_key(call: Any) -> str:
    """응답 1건을 구분하는 키 = 주소 + 요청 본문(키 정렬 JSON). 본문이 없거나 비면 주소만 (2026-11-16).

    왜: 한 주소로 모든 데이터를 주는 사이트(RPC 형태)는 분류·상품·문서 목록이 주소로 구분되지 않는다.
    잘못된 입력(dict 아님, path 가 비었거나 문자열 아님) → ValueError.
    """
    if not isinstance(call, dict) or not isinstance(call.get("path"), str) or not call["path"]:
        raise ValueError("call must be a dict with a non-empty path")
    body = call.get("body")
    if not body:
        return call["path"]
    return call["path"] + "?" + json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)


def _key_or_path(item: Any) -> str:
    """content_calls 용: call_key 를 쓰되, 모양이 이상한 항목은 예전처럼 path 문자열로 본다."""
    try:
        return call_key(item)
    except ValueError:
        return str(item.get("path")) if isinstance(item, dict) else ""


def content_calls(calls: Any, page_marks: Any) -> list[dict]:
'''

PAGES_OLD = '            pages_of.setdefault(str(item.get("path")), set()).add(page_no)\n'
PAGES_NEW = '            pages_of.setdefault(_key_or_path(item), set()).add(page_no)   # 2026-11-16: 주소+요청 본문\n'
RETURN_OLD = '    return [item for item in calls if len(pages_of.get(str(item.get("path")), set())) < 2]\n'
RETURN_NEW = '    return [item for item in calls if len(pages_of.get(_key_or_path(item), set())) < 2]\n'

USED1_OLD = '''                if any(f"{current['path']}::{p}" not in used_lists for p in earlier):\n'''
USED1_NEW = ('''                # 2026-11-16: 같은 주소의 다른 목록(RPC 형태)을 구분하려고 주소+요청 본문 키를 쓴다.\n'''
             '''                if any(f"{call_key(current)}::{p}" not in used_lists for p in earlier):\n''')
USED2_OLD = '''                key = f"{current['path']}::{list_path}"\n'''
USED2_NEW = '''                key = f"{call_key(current)}::{list_path}"      # 2026-11-16: 주소+요청 본문 기준\n'''

EDITS = {TARGET: [(KEY_OLD, KEY_NEW), (PAGES_OLD, PAGES_NEW), (RETURN_OLD, RETURN_NEW),
                  (USED1_OLD, USED1_NEW), (USED2_OLD, USED2_NEW)]}


def main() -> int:
    apply = sys.stdin.read().strip() == "apply"
    texts = {}
    for rel, pairs in EDITS.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        for old, _ in pairs:
            count = text.count(old)
            print(f"[check] {rel}: 원문 {count}회")
            if count != 1:
                print("중단: 원문이 정확히 1번이 아님"); return 2
        texts[rel] = text
    if not apply:
        print("dry-run: 변경 없음"); return 0
    for rel, text in texts.items():
        target, backup = ROOT / rel, BACKUP_DIR / rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)                               # 원본 보존
        for old, new in EDITS[rel]:
            text = text.replace(old, new, 1)
        target.write_text(text, encoding="utf-8")
        try:
            py_compile.compile(str(target), doraise=True)
        except py_compile.PyCompileError as error:
            shutil.copy2(backup, target)
            print("중단: 컴파일 실패로 원복", rel, error); return 3
        print(f"[applied] {rel} (백업 {backup.relative_to(ROOT)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
