"""시작 페이지 → 공시실·상품목록 메뉴 이동(goto/click) 수정 적용기 (LuckyBoys 2026-11-15 "A+B", "일반화").

배경
    공식 호스트는 맞게 골랐지만 검색 결과 URL 이 목록(JSON)을 부르지 않는 안내 페이지라 실패했다.
    Playwright 실측: 메뉴는 진짜 주소 링크(goto)도, href="#"·javascript: 로 스크립트가 여는 메뉴(click)도 있다.
    LuckyBoys: "소스를 그곳에 맞추면 바뀌면 못 찾는다, 일반화" → 사이트 주소·선택자 없이
    '메뉴 글자 키워드(config)' + '같은 호스트' + '주소면 이동, 아니면 클릭' 규칙만 쓴다.
동작: 표준입력 'apply' 가 아니면 dry-run(원문 1회 존재 검사만). apply 면 백업 → 치환 → 컴파일 검사 → 실패 시 원복.
      앞서 만든(교체된) 내 임시 파일 2개는 apply 때 지운다.
"""
import py_compile
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKUP_DIR = ROOT / "harness/backups/autodiscover_start_link"

CONFIG_OLD = '    "work_subdir": "insurance_docs/_autodiscover",\n}\n'
CONFIG_NEW = ('    "work_subdir": "insurance_docs/_autodiscover",\n'
              '    # 2026-11-15 LuckyBoys "A+B·일반화": 시작 페이지가 목록(JSON)을 부르지 않으면 같은 사이트 메뉴에서\n'
              '    # 이 글자가 들어간 링크로 옮겨 간다(앞일수록 우선). 특정 회사·URL 이 아니라 공시실 공통 메뉴 이름이다.\n'
              '    "start_link_keywords": ["상품목록", "판매상품", "상품공시", "공시실"],\n'
              '    "start_link_max_hops": 3,          # 옮겨 가는 최대 횟수(안내 → 공시실 → 상품공시 → 상품목록)\n'
              '    "start_link_max_links": 2000,      # 한 화면에서 모을 링크 수 상한\n'
              '}\n')

FUNC_OLD = "\n\ndef capture_run(start: dict, keyword: str, choice: int = 0) -> dict:\n"
FUNC_NEW = '''

# 화면의 링크(a[href])를 모으고, 클릭할 수 있게 순번 표시(data-sps-start)를 단다. 상한은 config.
_LINKS_JS = """(limit) => Array.from(document.querySelectorAll('a[href]')).slice(0, limit).map((a, i) => {
    a.setAttribute('data-sps-start', String(i));
    return {index: i, href: a.href, text: (a.innerText || a.textContent || a.title || '').trim().slice(0, 100)};
})"""


def start_link_key(item: dict, page_url: str) -> str:
    """시도한 메뉴를 기억할 키. 진짜 주소면 그 주소, 같은 페이지 메뉴(#·javascript:)면 '현재 페이지|글자'."""
    href = str(item.get("href", ""))
    same_page = href.startswith("javascript:") or href.split("#")[0] == page_url.split("#")[0]
    return f"{page_url.split('#')[0]}|{_text(str(item.get('text') or ''))}" if same_page else href.split("#")[0]


def pick_start_link(links: Any, keywords: Any, host: Any, page_url: Any, tried: Any) -> dict | None:
    """목록을 부르지 않는 시작 페이지에서 다음에 누를 메뉴를 고른다 (2026-11-15 LuckyBoys "A+B·일반화").

    - 후보: 링크 글자에 keywords 중 하나가 있고, 같은 호스트(또는 javascript:/# 같은 페이지 메뉴)인 것
    - 우선순위: keywords 앞쪽 키워드 → 같은 순위면 화면에 먼저 나온 링크
    - 결과: {"index", "href", "text", "action": "goto"(진짜 주소) | "click"(같은 페이지 메뉴), "key"}
    - tried(start_link_key 목록)에 있는 후보는 다시 고르지 않는다. 없으면 None(추측 이동 없음).
    잘못된 입력: links 목록 아님 / keywords 비었거나 목록 아님 / host·page_url 비었음 → ValueError.
    모양이 잘못된 링크 항목(dict 아님, href·index 없음)은 건너뛴다.
    """
    if not isinstance(links, list):
        raise ValueError("links must be a list")
    if not isinstance(keywords, list) or not keywords or not all(isinstance(k, str) and k for k in keywords):
        raise ValueError("keywords must be a non-empty list of text")
    if not isinstance(host, str) or not host:
        raise ValueError("host must be non-empty text")
    if not isinstance(page_url, str) or not page_url:
        raise ValueError("page_url must be non-empty text")
    done = set(tried or [])
    best: tuple[int, int, dict] | None = None
    for order, item in enumerate(links):
        if not isinstance(item, dict) or not isinstance(item.get("href"), str) or not isinstance(item.get("index"), int):
            continue
        href = item["href"]
        parts = urllib.parse.urlsplit(href)
        if href.startswith("javascript:") or href.split("#")[0] == page_url.split("#")[0]:
            action = "click"                                  # 같은 페이지에서 스크립트가 여는 메뉴
        elif parts.scheme in ("http", "https") and parts.hostname == host:
            action = "goto"                                   # 같은 사이트의 진짜 주소
        else:
            continue                                          # 다른 사이트·이상한 주소는 제외
        text = _text(str(item.get("text") or ""))
        rank = next((i for i, k in enumerate(keywords) if _text(k) in text), None)
        key = start_link_key(item, page_url)
        if rank is None or key in done:
            continue
        if best is None or (rank, order) < best[:2]:
            best = (rank, order, {"index": item["index"], "href": href, "text": item.get("text"),
                                  "action": action, "key": key})
    return best[2] if best else None


def capture_run(start: dict, keyword: str, choice: int = 0) -> dict:
'''

GOTO_OLD = '''        page.goto(start["url"], wait_until="networkidle", timeout=_SETTINGS["page_timeout_ms"])
        if not calls:
            browser.close()
            raise ValueError("start page made no JSON list request")
'''
GOTO_NEW = '''        page.goto(start["url"], wait_until="networkidle", timeout=_SETTINGS["page_timeout_ms"])
        # 2026-11-15 LuckyBoys "A+B·일반화": 시작 페이지가 목록을 부르지 않으면(안내·공시실 첫 화면 등)
        # 같은 사이트 메뉴의 키워드 링크를 config 상한까지 따라간다(진짜 주소는 이동, # 메뉴는 클릭).
        tried_links: list[str] = []
        hops: list[dict] = []
        while not calls and len(hops) < int(_SETTINGS["start_link_max_hops"]):
            links = page.evaluate(_LINKS_JS, int(_SETTINGS["start_link_max_links"]))
            picked = pick_start_link(links, list(_SETTINGS["start_link_keywords"]), host, page.url, tried_links)
            if picked is None:
                break
            tried_links.append(picked["key"])
            hops.append({"from": page.url, "text": picked["text"], "action": picked["action"]})
            try:
                if picked["action"] == "goto":
                    page.goto(picked["href"], wait_until="networkidle", timeout=_SETTINGS["page_timeout_ms"])
                else:
                    page.click(f'[data-sps-start="{picked["index"]}"]', timeout=_SETTINGS["click_wait_ms"])
                    page.wait_for_load_state("networkidle", timeout=_SETTINGS["page_timeout_ms"])
            except Exception as error:  # noqa: BLE001 - 숨은 메뉴 등은 다음 후보로 넘어간다
                hops[-1]["error"] = f"{type(error).__name__}: {str(error)[:120]}"
        if not calls:
            browser.close()
            # 수리 단계가 원인을 알 수 있게 따라간 메뉴 기록을 오류에 남긴다.
            raise ValueError(f"start page made no JSON list request; hops={json.dumps(hops, ensure_ascii=False)[:300]}")
        if hops:
            start = {**start, "url": page.url.split("#")[0]}   # 프로파일 추론·Referer 는 목록을 부른 페이지 기준
'''

TARGET = "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
EDITS = {"config.py": [(CONFIG_OLD, CONFIG_NEW)], TARGET: [(FUNC_OLD, FUNC_NEW), (GOTO_OLD, GOTO_NEW)]}
# 이 수정으로 대체된, 이번 세션에 내가 만든 커밋 안 된 파일
SUPERSEDED = ["FastAPI/LangGraph/apply_start_link_hop_fix.py", "harness/tests/test_autodiscover_start_link_hop.py"]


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
    print("[superseded]", {p: (ROOT / p).exists() for p in SUPERSEDED})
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
    for rel in SUPERSEDED:
        if (ROOT / rel).exists():
            (ROOT / rel).unlink()
            print(f"[removed] {rel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
