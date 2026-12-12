"""메뉴 따라가기 보강 적용기: 사이트 첫 화면 되돌아가기 + 공통 데이터 제외 + 문서(.pdf) 신호 (LuckyBoys 2026-11-15).

배경(실측 failure_20261115T214659_choice0.json): 안내 페이지의 '공시실'(href="#")을 눌러도 화면이 그대로라
    후보가 없어 멈췄다. 첫 화면·공시실 화면은 메뉴 JSON 을 불러와 '목록을 불렀다'만으로는 문서 목록을 알 수 없다.
규칙(사이트 이름·URL 하드코딩 없음): site_home / content_calls / has_document_signal / pick_list_call
동작: 표준입력 'apply' 가 아니면 dry-run(원문 1회 존재 검사만). apply 면 백업 → 치환 → 컴파일 검사 → 실패 시 원복.
"""
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "harness/backups/autodiscover_start_fallback"

CONFIG_OLD = '    "start_link_max_hops": 3,          # 옮겨 가는 최대 횟수(안내 → 공시실 → 상품공시 → 상품목록)\n'
CONFIG_NEW = ('    # 옮겨 가는 최대 횟수. 메리츠 실측 경로 예: 안내(클릭 무반응) → 첫 화면 → 공시실 → 상품공시 → 상품목록 = 5\n'
              '    "start_link_max_hops": 5,\n')

HELPERS_OLD = "\n\ndef start_link_key(item: dict, page_url: str) -> str:\n"
HELPERS_NEW = '''

def site_home(url: Any) -> str:
    """현재 주소의 사이트 첫 화면 'scheme://호스트(:포트)/' 를 돌려준다(경로·질의·# 제거).

    고를 메뉴가 없을 때 첫 화면 메뉴에서 다시 찾기 위해 쓴다. 잘못된 입력(절대 http(s) 주소 아님) → ValueError.
    """
    if not isinstance(url, str) or not url:
        raise ValueError("url must be non-empty text")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"url must be absolute http(s): {url!r}")
    return f"{parts.scheme}://{parts.netloc}/"


def content_calls(calls: Any, page_marks: Any) -> list[dict]:
    """페이지마다 받은 응답 중 '2개 이상 페이지에서 반복된 경로'(메뉴·공통 데이터)를 뺀 응답만 돌려준다.

    page_marks: 각 페이지를 열기 시작한 시점의 len(calls) 목록(0 이상, 줄어들지 않음, len(calls) 이하).
    페이지가 하나면 아무것도 빼지 않는다(기존 사이트 동작 유지). 잘못된 입력 → ValueError.
    """
    if not isinstance(calls, list):
        raise ValueError("calls must be a list")
    if not isinstance(page_marks, list) or not page_marks:
        raise ValueError("page_marks must be a non-empty list")
    previous = 0
    for mark in page_marks:
        if isinstance(mark, bool) or not isinstance(mark, int) or mark < previous or mark > len(calls):
            raise ValueError("page_marks must be non-decreasing ints within calls")
        previous = mark
    pages_of: dict[str, set[int]] = {}
    bounds = list(page_marks) + [len(calls)]
    for page_no in range(len(page_marks)):
        for item in calls[bounds[page_no]:bounds[page_no + 1]]:
            pages_of.setdefault(str(item.get("path")), set()).add(page_no)
    return [item for item in calls if len(pages_of.get(str(item.get("path")), set())) < 2]


def has_document_signal(calls: Any, keyword: Any) -> bool:
    """받은 응답에 문서 파일(.pdf) 흔적이 있는지 본다(메뉴를 따라가다 '문서 목록 도착'을 판정).

    문서 키워드('약관') 글자만으로는 신호로 보지 않는다(메뉴·하단에 '이용약관' 같은 글자가 흔해 오판).
    잘못된 입력(calls 목록 아님, keyword 빈 값) → ValueError.
    """
    if not isinstance(calls, list):
        raise ValueError("calls must be a list")
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    return any(".pdf" in json.dumps(item.get("response"), ensure_ascii=False).lower()
               for item in calls if isinstance(item, dict))


def pick_list_call(calls: Any, keyword: Any) -> dict:
    """목록 내려가기를 시작할 응답: 문서 신호가 있는 마지막 응답, 없으면 예전처럼 마지막 응답.

    잘못된 입력 → ValueError, 응답이 하나도 없으면 ValueError.
    """
    if not isinstance(calls, list) or not isinstance(keyword, str) or not keyword:
        raise ValueError("calls must be a list and keyword non-empty text")
    if not calls:
        raise ValueError("no JSON calls to start from")
    with_signal = [item for item in calls if has_document_signal([item], keyword)]
    return with_signal[-1] if with_signal else calls[-1]


def start_link_key(item: dict, page_url: str) -> str:
'''

LOOP_OLD = '''        tried_links: list[str] = []
        hops: list[dict] = []
        while not calls and len(hops) < int(_SETTINGS["start_link_max_hops"]):
            links = page.evaluate(_LINKS_JS, int(_SETTINGS["start_link_max_links"]))
            picked = pick_start_link(links, list(_SETTINGS["start_link_keywords"]), host, page.url, tried_links)
            if picked is None:
                break
            tried_links.append(picked["key"])
            hops.append({"from": page.url, "text": picked["text"], "action": picked["action"]})
'''
LOOP_NEW = '''        tried_links: list[str] = []
        hops: list[dict] = []
        page_marks = [0]                  # 페이지마다 응답이 시작되는 위치(공통 데이터 판정용)
        went_home = False
        # 처음 연 페이지가 바로 목록을 부르면 예전처럼 멈춘다. 메뉴를 따라가는 중이면
        # 공통 데이터(여러 페이지 반복)를 뺀 응답에 문서(.pdf) 신호가 생길 때까지 계속 간다.
        while ((not calls) or (hops and not has_document_signal(content_calls(calls, page_marks), keyword))) \\
                and len(hops) < int(_SETTINGS["start_link_max_hops"]):
            links = page.evaluate(_LINKS_JS, int(_SETTINGS["start_link_max_links"]))
            picked = pick_start_link(links, list(_SETTINGS["start_link_keywords"]), host, page.url, tried_links)
            if picked is None and not went_home:
                # 고를 메뉴가 없으면 사이트 첫 화면으로 한 번 가서 이어 찾는다(주소는 현재 주소에서 만든다).
                went_home = True
                home = site_home(page.url)
                if home not in tried_links and home.split("#")[0] != page.url.split("#")[0]:
                    picked = {"index": -1, "href": home, "text": "(site home)", "action": "goto", "key": home}
            if picked is None:
                break
            tried_links.append(picked["key"])
            hops.append({"from": page.url, "text": picked["text"], "action": picked["action"]})
            page_marks.append(len(calls))
'''

CHAIN_OLD = '        chain = [calls[-1]]           # 마지막으로 받은 목록 응답부터 내려간다\n'
CHAIN_NEW = ('        # 2026-11-15: 메뉴를 따라왔으면 공통 데이터를 뺀 응답 중 문서 신호가 있는 것부터 내려간다\n'
             '        # (없으면 예전처럼 마지막 응답). 시작 페이지가 바로 목록을 불렀으면 page_marks 가 1개라 기존과 같다.\n'
             '        chain = [pick_list_call(content_calls(calls, page_marks) or calls, keyword)]\n')

TARGET = "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
EDITS = {"config.py": [(CONFIG_OLD, CONFIG_NEW)],
         TARGET: [(HELPERS_OLD, HELPERS_NEW), (LOOP_OLD, LOOP_NEW), (CHAIN_OLD, CHAIN_NEW)]}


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
