#!/usr/bin/env python3
"""
메리츠화재 공시실 '약관' PDF 전용 다운로더 (LangGraph + Playwright + Requests)
- StateGraph 기반 상태 머신으로 [목록 수집 -> URL 추출 -> PDF 스트리밍 저장 -> 분기/종료]를 제어합니다.
- 456건 이상 순회를 위해 invoke 시 recursion_limit=2000을 적용합니다.

# /data/vm_project/venv/bin/python - << 'EOF'
# p = '/data/vm_project/crawler/multi/meritz_langgraph_downloader.py'
# s = open(p, encoding='utf-8').read()
# old = '''        assert holder.page is not None
#         holder.captured_get_url = None
#         clicked = holder.page.evaluate('''
# new = '''        assert holder.page is not None
#         holder.captured_get_url = None
#         try:
#             if "product-list.do" not in holder.page.url:
#                 holder.page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
#                 holder.page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)
#             clicked = holder.page.evaluate('''
# old2 = '''        if clicked:
#             for _ in range(24):
#                 if holder.captured_get_url:
#                     break
#                 holder.page.wait_for_timeout(250)

#         return {"current_url": holder.captured_get_url or ""}'''
# new2 = '''            if clicked:
#                 for _ in range(24):
#                     if holder.captured_get_url:
#                         break
#                     holder.page.wait_for_timeout(250)
#         except Exception as e:
#             print(f"  [meritz] ({idx + 1}/{len(state['rows'])}) 페이지 복구 후 건너뜀 ({name}): {e}")
#             try:
#                 holder.page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
#                 holder.page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)
#             except Exception:
#                 pass
#             return {"current_url": "", "current_idx": idx + 1}

#         return {"current_url": holder.captured_get_url or ""}'''
# if old in s and old2 in s:
#     s = s.replace(old, new, 1).replace(old2, new2, 1)
#     open(p, 'w', encoding='utf-8').write(s)
#     print("PATCHED")
# EOF
# cd /data/vm_project/crawler/multi
# /data/vm_project/venv/bin/python meritz_langgraph_downloader.py --output ./output/meritz --limit 0
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any, Literal, TypedDict

import requests
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from playwright.sync_api import Browser, Page, Playwright, Route, sync_playwright

LIST_URL = "https://www.meritzfire.com/disclosure/product-announcement/product-list.do#!/"
DOWNLOAD_ENDPOINT = "https://www.meritzfire.com/hp/fileDownload.do"
EXCLUDE_KEYWORDS = ("사업방법서", "사용방법서", "상품요약서", "요약서", "핵심설명서", "상품설명서")
REQUEST_DELAY_SEC = 1.2


class MeritzState(TypedDict):
    output_dir: str
    limit: int
    download: bool
    headless: bool
    rows: list[dict[str, Any]]
    current_idx: int
    current_url: str
    results: list[dict[str, Any]]
    blocked: bool
    error: str


class BrowserSessionHolder:
    """LangGraph 노드 간 Playwright 브라우저 및 requests 세션을 안전하게 공유."""

    def __init__(self) -> None:
        self.pw: Playwright | None = None
        self.browser: Browser | None = None
        self.page: Page | None = None
        self.req_session: requests.Session | None = None
        self.captured_get_url: str | None = None

    def start(self, headless: bool) -> Page:
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.launch(
            headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = self.browser.new_context(
            accept_downloads=False,
            locale="ko-KR",
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        )
        context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
        self.page = context.new_page()

        def handle_route(route: Route) -> None:
            req = route.request
            if "/hp/fileDownload.do" in req.url:
                if req.method == "GET":
                    self.captured_get_url = req.url
                    route.abort()
                    return
                if req.method == "POST" and req.post_data and "path=" in req.post_data:
                    qs = re.sub(r"(^|&)check=Y(&|$)", r"\1check=N\2", req.post_data)
                    if not self.captured_get_url:
                        self.captured_get_url = f"{DOWNLOAD_ENDPOINT}?{qs}"
            route.continue_()

        self.page.route("**/hp/fileDownload.do*", handle_route)
        return self.page

    def sync_cookies(self) -> None:
        if not self.page:
            return
        sess = requests.Session()
        sess.headers.update(
            {
                "User-Agent": self.page.evaluate("() => navigator.userAgent"),
                "Referer": LIST_URL,
            }
        )
        for c in self.page.context.cookies():
            sess.cookies.set(c["name"], c["value"], domain=c.get("domain", ""))
        self.req_session = sess

    def close(self) -> None:
        if self.browser:
            self.browser.close()
        if self.pw:
            self.pw.stop()


def clean_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", name)
    return re.sub(r"\s+", " ", cleaned).strip()[:80]


def is_excluded(text: str) -> bool:
    return any(kw in text for kw in EXCLUDE_KEYWORDS)


def build_meritz_graph(holder: BrowserSessionHolder):
    def collect_list_node(state: MeritzState) -> dict[str, Any]:
        out_dir = Path(state["output_dir"])
        (out_dir / "pdfs").mkdir(parents=True, exist_ok=True)

        page = holder.start(headless=state["headless"])
        print(f"[meritz] 공시실 접속 중: {LIST_URL}")
        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
        try:
            page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)
        except Exception:
            print(f"[meritz] 직접 진입 지연/차단 의심 (url={page.url}, title={page.title()}) -> disclosure.do 경유 시도")
            page.goto("https://www.meritzfire.com/disclosure.do", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(1500)
            page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)

        if re.search(r"captcha|보안문자|접근차단|login", f"{page.url} {page.title()}", re.IGNORECASE):
            return {"blocked": True, "error": f"차단 또는 로그인 페이지 감지: {page.url}"}

        rows: list[dict[str, Any]] = page.evaluate(
            """() => {
                const trs = Array.from(document.querySelectorAll('table tbody tr'));
                const out = [];
                trs.forEach((tr, idx) => {
                    const tds = tr.querySelectorAll('td');
                    const name = tds[0] ? (tds[0].textContent || '').replace(/\\s+/g, ' ').trim() : '';
                    const startDate = tds[1] ? (tds[1].textContent || '').trim() : '';
                    const endDate = tds[2] ? (tds[2].textContent || '').trim() : '';
                    const hasTermBtn = Array.from(tr.querySelectorAll('a.btn_file')).some(a => {
                        const t = a.textContent || '';
                        return t.includes('약관') && !t.includes('사업방법서') && !t.includes('사용방법서') && !t.includes('요약서');
                    });
                    if (name && hasTermBtn) out.push({ idx, name, startDate, endDate });
                });
                return out;
            }"""
        )

        limit = state["limit"]
        target_rows = rows[:limit] if limit > 0 else rows
        print(f"[meritz] 전체 {len(rows)}건 중 {len(target_rows)}건 수집 예정")
        holder.sync_cookies()
        return {"rows": target_rows, "current_idx": 0}

    def resolve_url_node(state: MeritzState) -> dict[str, Any]:
        idx = state["current_idx"]
        row = state["rows"][idx]
        name = row["name"]
        out_dir = Path(state["output_dir"])
        fname = f"{idx + 1:03d}_{clean_filename(name)}_약관.pdf"
        save_path = out_dir / "pdfs" / fname

        if is_excluded(name):
            return {"current_url": "", "current_idx": idx + 1}

        if state["download"] and save_path.exists() and save_path.stat().st_size > 1000:
            results = list(state["results"])
            results.append(
                {
                    "insurerId": "meritz",
                    "insurerName": "메리츠화재",
                    "productName": name,
                    "startDate": row["startDate"],
                    "endDate": row["endDate"],
                    "title": f"{name}_약관",
                    "pdfUrl": "cached",
                    "localPath": str(save_path),
                    "bytes": save_path.stat().st_size,
                }
            )
            return {"current_url": "", "results": results, "current_idx": idx + 1}

        assert holder.page is not None
        holder.captured_get_url = None
        try:
            if "product-list.do" not in holder.page.url:
                holder.page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
                holder.page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)
            clicked = holder.page.evaluate(
            """(rowIdx) => {
                const tr = document.querySelectorAll('table tbody tr')[rowIdx];
                if (!tr) return false;
                const btn = Array.from(tr.querySelectorAll('a.btn_file')).find(
                    a => (a.textContent || '').includes('약관')
                );
                if (btn) { btn.click(); return true; }
                return false;
            }""",
            row["idx"],
        )

            if clicked:
                for _ in range(24):
                    if holder.captured_get_url:
                        break
                    holder.page.wait_for_timeout(250)
        except Exception as e:
            print(f"  [meritz] ({idx + 1}/{len(state['rows'])}) 페이지 복구 후 건너뜀 ({name}): {e}")
            try:
                holder.page.goto(LIST_URL, wait_until="domcontentloaded", timeout=45000)
                holder.page.wait_for_selector("table tbody tr a.btn_file", state="attached", timeout=30000)
            except Exception:
                pass
            return {"current_url": "", "current_idx": idx + 1}

        return {"current_url": holder.captured_get_url or ""}

    def download_pdf_node(state: MeritzState) -> dict[str, Any]:
        idx = state["current_idx"]
        row = state["rows"][idx]
        name = row["name"]
        url = state["current_url"]
        out_dir = Path(state["output_dir"])
        fname = f"{idx + 1:03d}_{clean_filename(name)}_약관.pdf"
        save_path = out_dir / "pdfs" / fname

        results = list(state["results"])
        item: dict[str, Any] = {
            "insurerId": "meritz",
            "insurerName": "메리츠화재",
            "productName": name,
            "startDate": row["startDate"],
            "endDate": row["endDate"],
            "title": f"{name}_약관",
            "pdfUrl": url,
        }

        if state["download"] and url and holder.req_session:
            try:
                with holder.req_session.get(url, stream=True, timeout=60) as resp:
                    if resp.status_code in (401, 403, 429):
                        (out_dir / "checkpoint.json").write_text(
                            json.dumps({"stoppedAtIndex": idx, "status": resp.status_code, "product": name}, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                        return {"blocked": True, "error": f"HTTP {resp.status_code} 차단 감지"}

                    if resp.status_code == 200:
                        tmp_path = save_path.with_suffix(".pdf.part")
                        size = 0
                        valid = True
                        with open(tmp_path, "wb") as f:
                            for chunk in resp.iter_content(chunk_size=65536):
                                if not chunk:
                                    continue
                                if size == 0 and chunk[:4] != b"%PDF":
                                    valid = False
                                    break
                                f.write(chunk)
                                size += len(chunk)
                        if valid and size > 0:
                            tmp_path.replace(save_path)
                            item["localPath"] = str(save_path)
                            item["bytes"] = size
                            print(f"  [meritz] ({idx + 1}/{len(state['rows'])}) 저장: {fname} ({size:,} bytes)")
                        else:
                            tmp_path.unlink(missing_ok=True)
                            print(f"  [meritz] ({idx + 1}/{len(state['rows'])}) PDF 아님: {name}")
            except requests.RequestException as e:
                print(f"  [meritz] ({idx + 1}/{len(state['rows'])}) 요청 실패 ({name}): {e}")
            time.sleep(REQUEST_DELAY_SEC)

        results.append(item)
        if (idx + 1) % 20 == 0:
            (out_dir / "terms.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

        return {"results": results, "current_idx": idx + 1, "current_url": ""}

    def finalize_node(state: MeritzState) -> dict[str, Any]:
        out_dir = Path(state["output_dir"])
        json_path = out_dir / "terms.json"
        json_path.write_text(json.dumps(state["results"], ensure_ascii=False, indent=2), encoding="utf-8")
        if state["blocked"]:
            print(f"[meritz] 차단으로 중단됨: {state['error']}")
        else:
            print(f"[meritz] 완료: 총 {len(state['results'])}건 저장 -> {json_path}")
        return {}

    def route_after_list(state: MeritzState) -> Literal["resolve_url", "finalize"]:
        if state["blocked"] or not state["rows"]:
            return "finalize"
        return "resolve_url"

    def route_after_resolve(state: MeritzState) -> Literal["download_pdf", "resolve_url", "finalize"]:
        if state["blocked"]:
            return "finalize"
        if state["current_url"]:
            return "download_pdf"
        if state["current_idx"] < len(state["rows"]):
            return "resolve_url"
        return "finalize"

    def route_after_download(state: MeritzState) -> Literal["resolve_url", "finalize"]:
        if state["blocked"] or state["current_idx"] >= len(state["rows"]):
            return "finalize"
        return "resolve_url"

    builder = StateGraph(MeritzState)
    builder.add_node("collect_list", collect_list_node)
    builder.add_node("resolve_url", resolve_url_node)
    builder.add_node("download_pdf", download_pdf_node)
    builder.add_node("finalize", finalize_node)

    builder.add_edge(START, "collect_list")
    builder.add_conditional_edges("collect_list", route_after_list)
    builder.add_conditional_edges("resolve_url", route_after_resolve)
    builder.add_conditional_edges("download_pdf", route_after_download)
    builder.add_edge("finalize", END)

    return builder.compile(checkpointer=MemorySaver())


def main() -> None:
    parser = argparse.ArgumentParser(description="LangGraph 기반 메리츠화재 약관 PDF 다운로더")
    parser.add_argument("--output", default="./output/meritz", help="저장 폴더 경로")
    parser.add_argument("--limit", type=int, default=5, help="수집 건수 제한 (0이면 전체)")
    parser.add_argument("--no-download", action="store_true", help="PDF 저장 없이 목록만 수집")
    parser.add_argument("--show-browser", action="store_true", help="브라우저 창 표시")
    args = parser.parse_args()

    holder = BrowserSessionHolder()
    app = build_meritz_graph(holder)
    init_state: MeritzState = {
        "output_dir": str(Path(args.output).resolve()),
        "limit": args.limit,
        "download": not args.no_download,
        "headless": not args.show_browser,
        "rows": [],
        "current_idx": 0,
        "current_url": "",
        "results": [],
        "blocked": False,
        "error": "",
    }

    try:
        app.invoke(
            init_state,
            config={"configurable": {"thread_id": "meritz-terms"}, "recursion_limit": 2000},
        )
    finally:
        holder.close()


if __name__ == "__main__":
    main()