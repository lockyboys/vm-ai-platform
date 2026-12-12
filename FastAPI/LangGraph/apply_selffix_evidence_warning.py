"""자가 수리 보강 적용기: 목록 단계 증빙 + 도구 결과 지어내기 금지 경고 (LuckyBoys 2026-11-16).

source_patch(git apply)가 persona_repair_chain.py 에서 원인 불명으로 거부되어, '정확히 1번 나오는 원문 → 새 문장'
치환을 dry-run → apply 로 한다. 표준입력 'apply' 가 아니면 dry-run. apply 면 백업 → 치환 → 컴파일 검사 → 실패 시 원복.
(PLAN 줄 꾸밈 기호 수정은 common/persona_source.py 에 source_patch 로 이미 반영)
"""
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "harness/backups/selffix_evidence_warning"

CHAIN_OLD = '''    parts.append(f"[이번 단계 지시]\\n{instruction}")
    return "\\n\\n".join(parts)
'''
CHAIN_NEW = '''    parts.append(f"[이번 단계 지시]\\n{instruction}")
    parts.append(TOOL_HONESTY_WARNING)       # 2026-11-16: 모든 단계에 도구 결과 지어내기 금지 경고
    return "\\n\\n".join(parts)


# 2026-11-16 LuckyBoys "OLLAMA 에게 도구를 부르지 않고 결과를 지어내지 않도록 경고": 11/14 수리 기록에서 모델이
# 실제 도구 호출 없이 '<tool_code>…<tool_output>…' 텍스트로 가짜 sha256·가짜 소스를 써 아무것도 고치지 못했다.
TOOL_HONESTY_WARNING = (
    "[도구 사용 규칙 — 반드시 지킬 것]\\n"
    "- 파일 읽기·수정·테스트는 실제 도구 호출(tool call)로만 한다. <tool_code>, <tool_output>, print(도구(...)) 같은 "
    "텍스트로 도구를 부른 척하거나 결과를 흉내 내지 않는다.\\n"
    "- 도구 결과에 없는 sha256·소스 내용·테스트 결과·성공 보고를 지어내지 않는다.\\n"
    "- 도구를 쓸 수 없거나 결과가 없으면 '도구 호출 못 함' 또는 '미확인'이라고 그대로 쓴다.")
'''

STOP_OLD = '''        browser.close()
    raise ValueError(f"no '{keyword}' PDF reached within {_SETTINGS['max_depth']} clicks")
'''
STOP_NEW = '''        browser.close()
    # 2026-11-16 LuckyBoys "목록 단계에서 남는 증빙": 어느 페이지에서 어떤 목록을 따라 내려갔는지 오류에 남긴다.
    raise ValueError(describe_list_stop(keyword, start["url"], hops, [c.get("path") for c in chain], len(used_lists)))
'''

HELPER_OLD = "\n\ndef capture_run(start: dict, keyword: str, choice: int = 0) -> dict:\n"
HELPER_NEW = '''

MAX_LIST_STOP_CHARS = 380      # 오류 문장 상한(auto 가 attempt['error'] 를 400자로 자르므로 그 안에 들어가게)


def describe_list_stop(keyword: Any, start_url: Any, hops: Any, chain_paths: Any, clicked_lists: Any) -> str:
    """목록 단계 실패 오류 문장(2026-11-16). 앞부분은 예전 문구 그대로라 실패 서명·분류가 바뀌지 않는다.

    붙이는 증빙: start(목록을 부른 페이지) · hops(메뉴 이동 기록) · chain(내려간 목록 응답 경로) · clicked_lists(클릭한 목록 수)
    잘못된 입력(빈 키워드, 주소 아님, 목록 아님, 음수·bool 클릭 수) → ValueError.
    """
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if not isinstance(start_url, str) or not start_url:
        raise ValueError("start_url must be non-empty text")
    if not isinstance(hops, list) or not isinstance(chain_paths, list):
        raise ValueError("hops and chain_paths must be lists")
    if isinstance(clicked_lists, bool) or not isinstance(clicked_lists, int) or clicked_lists < 0:
        raise ValueError("clicked_lists must be a non-negative int")
    hop_text = json.dumps([{"text": h.get("text"), "action": h.get("action")} for h in hops if isinstance(h, dict)],
                          ensure_ascii=False)
    text = (f"no '{keyword}' PDF reached within {_SETTINGS['max_depth']} clicks; start={start_url}; "
            f"hops={hop_text}; chain={[str(p) for p in chain_paths]}; clicked_lists={clicked_lists}")
    return text[:MAX_LIST_STOP_CHARS]


def capture_run(start: dict, keyword: str, choice: int = 0) -> dict:
'''

EDITS = {
    "harness/mcp/agents/persona_repair_chain.py": [(CHAIN_OLD, CHAIN_NEW)],
    "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py": [(HELPER_OLD, HELPER_NEW), (STOP_OLD, STOP_NEW)],
}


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
