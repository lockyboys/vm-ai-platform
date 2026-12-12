"""시작 페이지에서 '공시실·상품목록' 메뉴 링크가 실제 화면(DOM)에 있는지 확인하는 읽기 전용 점검기.

배경(LuckyBoys 2026-11-15 "Hero로 못 찾아"): Hero 탐색은 Angular 화면이 그려지기 전 HTML 만 보아
    링크 0개였다. 수집기(Playwright)가 networkidle 뒤에 보는 DOM 에서는 메뉴 링크가 보이는지 확인한다.
입력: 표준입력 JSON {"urls": [...]} (없으면 onboard_search.json 의 start_urls + 결과의 같은 호스트 URL)
출력: 페이지별 링크 수, 키워드 링크 목록, XHR(JSON) 요청 경로. 클릭·입력·다운로드 없음.
"""
import json
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import config  # noqa: E402 - 루트 공통 설정

SETTINGS = config.PROFILE_AUTODISCOVER
KEYWORDS = ["상품목록", "판매상품", "상품공시", "공시실"]   # 점검용(적용 전이라 config 키가 아직 없을 수 있음)
LINKS_JS = """(limit) => Array.from(document.querySelectorAll('a[href]')).slice(0, limit)
    .map(a => ({href: a.href, text: (a.innerText || a.textContent || a.title || '').trim().slice(0, 100)}))"""


def main() -> None:
    from playwright.sync_api import sync_playwright

    request = json.loads(sys.stdin.read() or "{}")
    urls = request.get("urls") or []
    report = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        for url in urls:
            host = urllib.parse.urlsplit(url).hostname
            page = browser.new_context(user_agent=SETTINGS["user_agent"]).new_page()
            xhr = []
            page.on("response", lambda r: xhr.append(urllib.parse.urlsplit(r.url).path)
                    if r.request.resource_type in ("xhr", "fetch") else None)
            try:
                page.goto(url, wait_until="networkidle", timeout=SETTINGS["page_timeout_ms"])
                links = page.evaluate(LINKS_JS, 2000)
                hits = [l for l in links if urllib.parse.urlsplit(l["href"]).hostname == host
                        and any(k in l["text"].replace(" ", "") for k in KEYWORDS)]
                report.append({"url": url, "final_url": page.url, "link_count": len(links),
                               "keyword_links": hits[:20], "xhr_paths": sorted(set(xhr))[:30]})
            except Exception as error:  # noqa: BLE001 - 점검 결과로 그대로 보고
                report.append({"url": url, "error": f"{type(error).__name__}: {str(error)[:300]}"})
            page.context.close()
        browser.close()
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
