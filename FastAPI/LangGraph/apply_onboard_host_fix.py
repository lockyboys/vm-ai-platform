"""온보딩 공식 호스트 선택 수정 적용기 (LuckyBoys 2026-11-15 "A+B 처리").

왜 이 스크립트를 쓰나
    source_patch(git apply)가 같은 문맥에서 원인 불명으로 거부되어(바이트 확인 결과 CRLF 없음·문맥 동일),
    '정확히 1번 나오는 원문 → 새 문장' 치환을 dry-run → apply 두 단계로 한다.
동작
    - 표준입력이 'apply' 가 아니면 dry-run: 각 치환의 원문이 정확히 1번 있는지만 검사하고 아무것도 쓰지 않는다.
    - 'apply' 면: 원본을 harness/backups/onboard_official_host/ 에 백업 → 치환 → 컴파일 검사(py_compile)
      → 실패하면 원본 복원.
    - 새 테스트 파일을 날짜 없는 이름으로 옮긴다(LuckyBoys: "실제 사용하는 파일에 날짜 붙이지 말 것").
    - 이번 세션 진단용 임시 파일(내가 만든 것)은 지운다.
"""
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]                       # /data/vm_project
BACKUP_DIR = ROOT / "harness/backups/onboard_official_host"       # 원본 보존 위치(날짜 없는 이름)

CONFIG_OLD = ('    "onboard_query": "{company} {keyword} 공시실",   # 온보딩 검색어 틀(특정 사이트 이름 하드코딩 없음)\n'
              '}\n')
CONFIG_NEW = ('    "onboard_query": "{company} {keyword} 공시실",   # 온보딩 검색어 틀(특정 사이트 이름 하드코딩 없음)\n'
              '    # 2026-11-15 LuckyBoys "A+B": 온보딩에서 \'공식 사이트\'로 보지 않을 호스트(도메인 끝 일치).\n'
              '    # 메리츠 실측: 검색 1·2위가 네이버 블로그라 start_urls 가 블로그로 잡혀 탐색·자기 수리가 모두 실패했다.\n'
              '    # 특정 회사가 아니라 블로그·카페·영상 같은 \'제3자 글\' 호스트 목록이다. 필요하면 여기만 고친다.\n'
              '    "onboard_excluded_hosts": ["blog.naver.com", "cafe.naver.com", "post.naver.com", "kin.naver.com",\n'
              '                               "tistory.com", "brunch.co.kr", "blog.daum.net", "cafe.daum.net",\n'
              '                               "youtube.com", "wikipedia.org", "namu.wiki"],\n'
              '}\n')

FUNC_OLD = "\n\ndef search_start_urls(request: dict, search_fn: Callable[..., Any] = None) -> dict:\n"
FUNC_NEW = '''

def is_excluded_onboard_host(host: str) -> bool:
    """호스트가 '공식 사이트가 아닌 제3자 글' 호스트인지 판정한다 (2026-11-15 LuckyBoys "A+B").

    기준: config.SPS_WEB_SEARCH['onboard_excluded_hosts'] 의 각 항목과 '도메인 끝 일치'
          (항목과 같거나 '.항목'으로 끝남). 부분 문자열 일치는 쓰지 않는다
          (예: notblog.naver.com 은 blog.naver.com 이 아니다, naver.com.evil.example 도 아니다).
    잘못된 입력: 문자열이 아니거나 빈 값이면 ValueError (조용히 '공식'으로 통과시키지 않음).
    """
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host must be non-empty text")
    name = host.strip().lower().rstrip(".")
    for item in config.SPS_WEB_SEARCH.get("onboard_excluded_hosts", []):
        suffix = str(item).strip().lower().rstrip(".")
        if suffix and (name == suffix or name.endswith("." + suffix)):
            return True
    return False


def search_start_urls(request: dict, search_fn: Callable[..., Any] = None) -> dict:
'''

HOST_OLD = '''    host = urllib.parse.urlsplit(results[0]["url"]).hostname
    same_host = [r for r in results if urllib.parse.urlsplit(r["url"]).hostname == host][:MAX_ONBOARD_START_URLS]
    return {"result": "FOUND", "query": query, "host": host, "searched_kst": now(),
            "start_urls": [{"url": r["url"], "vars": {}} for r in same_host], "results": results}
'''
HOST_NEW = '''    # 2026-11-15 LuckyBoys "A+B": 예전에는 첫 결과의 호스트를 그대로 공식 사이트로 봐서, 블로그가 1위면
    # 블로그를 탐색했다(메리츠 실패 원인). 제3자 글 호스트는 건너뛰고 남은 첫 결과의 호스트를 쓴다.
    skipped_hosts: list[str] = []
    host = None
    for item in results:
        candidate = urllib.parse.urlsplit(item["url"]).hostname
        if is_excluded_onboard_host(candidate):
            if candidate not in skipped_hosts:
                skipped_hosts.append(candidate)        # 왜 건너뛰었는지 증빙(onboard_search.json)에 남긴다
            continue
        host = candidate
        break
    if host is None:
        # 공식 사이트 후보가 하나도 없으면 블로그로 추측 탐색하지 않고 실패와 근거를 남긴다.
        return {"result": "WEB_SEARCH_NO_OFFICIAL_HOST", "query": query, "searched_kst": now(),
                "skipped_hosts": skipped_hosts, "results": results}
    same_host = [r for r in results if urllib.parse.urlsplit(r["url"]).hostname == host][:MAX_ONBOARD_START_URLS]
    return {"result": "FOUND", "query": query, "host": host, "searched_kst": now(),
            "skipped_hosts": skipped_hosts,
            "start_urls": [{"url": r["url"], "vars": {}} for r in same_host], "results": results}
'''

COLLECTOR = "FastAPI/LangGraph/Agent_Import_PFDs/public_document_catalog_collector.py"
EDITS = {"config.py": [(CONFIG_OLD, CONFIG_NEW)], COLLECTOR: [(FUNC_OLD, FUNC_NEW), (HOST_OLD, HOST_NEW)]}

# 날짜 없는 이름으로 옮길 새 테스트(이번 세션에 만든 파일)
MOVES = [("harness/tests/test_onboard_official_host_20261115.py", "harness/tests/test_onboard_official_host.py")]
# 이번 세션 진단용 임시 파일(내가 만들었고 커밋 안 됨)
SCRATCH = ["FastAPI/LangGraph/show_line_bytes_20261115.py", "FastAPI/LangGraph/show_push_history_20261114.py"]


def main() -> int:
    apply = sys.stdin.read().strip() == "apply"
    texts = {}
    for rel, pairs in EDITS.items():
        text = (ROOT / rel).read_text(encoding="utf-8")
        for old, _new in pairs:
            count = text.count(old)
            print(f"[check] {rel}: 원문 {count}회")
            if count != 1:
                print("중단: 원문이 정확히 1번이 아님"); return 2
        texts[rel] = text
    for src, dst in MOVES:
        print(f"[move] {src} -> {dst} (원본 있음={ (ROOT / src).exists() }, 대상 있음={ (ROOT / dst).exists() })")
    for rel in SCRATCH:
        print(f"[scratch] {rel} 있음={(ROOT / rel).exists()}")
    if not apply:
        print("dry-run: 변경 없음"); return 0
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    for rel, text in texts.items():
        target = ROOT / rel
        backup = BACKUP_DIR / rel
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup)                               # 원본 보존
        for old, new in EDITS[rel]:
            text = text.replace(old, new, 1)
        target.write_text(text, encoding="utf-8")
        try:
            py_compile.compile(str(target), doraise=True)
        except py_compile.PyCompileError as error:
            shutil.copy2(backup, target)                           # 컴파일 실패 → 원본 복원
            print("중단: 컴파일 실패로 원복", rel, error); return 3
        print(f"[applied] {rel} (백업 {backup.relative_to(ROOT)})")
    for src, dst in MOVES:
        if (ROOT / src).exists() and not (ROOT / dst).exists():
            (ROOT / src).rename(ROOT / dst)
            print(f"[moved] {dst}")
    for rel in SCRATCH:
        if (ROOT / rel).exists():
            (ROOT / rel).unlink()
            print(f"[removed] {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
