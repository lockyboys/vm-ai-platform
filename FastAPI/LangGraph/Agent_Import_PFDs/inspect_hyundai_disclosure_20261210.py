"""
목적: 현대해상 공시실(menuId=100932)의 실제 DOM 구조(1~4단계 선택 UI)와
      목록 조회·PDF 다운로드 AJAX 엔드포인트를 Playwright로 1회 관찰한다.
입력: 없음 (고정 공개 URL: https://www.hi.co.kr/serviceAction.do?menuId=100932)
출력: 탐지된 XHR/Fetch 요청 목록, 1~4단계 DOM 요소 요약, 버튼 onclick/href 샘플 JSON
주의: 읽기 전용 관찰만 수행하며 파일 수정이나 대량 요청을 보내지 않는다.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402, F401 - 루트 공통 설정 준수
from playwright.async_api import async_playwright  # noqa: E402


async def inspect_hyundai() -> dict:
    """현대해상 공시실 페이지의 초기 DOM과 2~4단계 클릭 시 발생하는 XHR을 수집한다."""
    url = "https://www.hi.co.kr/serviceAction.do?menuId=100932"
    xhr_logs: list[dict] = []

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        page = await context.new_page()

        async def _on_response(resp):
            rtype = resp.request.resource_type
            if rtype in {"xhr", "fetch"} or "Action" in resp.url or ".do" in resp.url or "FileAction" in resp.url:
                item = {
                    "url": resp.url,
                    "method": resp.request.method,
                    "status": resp.status,
                    "resource_type": rtype,
                    "post_data": (resp.request.post_data or "")[:500],
                }
                try:
                    ct = resp.headers.get("content-type", "")
                    item["content_type"] = ct
                    if "json" in ct or "text" in ct or "javascript" in ct:
                        body = await resp.text()
                        item["body_preview"] = body[:600]
                except Exception as exc:
                    item["body_error"] = str(exc)[:120]
                xhr_logs.append(item)

        page.on("response", lambda r: asyncio.create_task(_on_response(r)))

        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(4)

        dom_info = await page.evaluate(
            """() => {
                const scripts = Array.from(document.querySelectorAll('script'))
                  .map(s => s.src || (s.textContent || '').slice(0, 300))
                  .filter(s => s.includes('100932') || s.includes('FileAction') || s.includes('serviceAction') || s.includes('gongsi') || s.includes('공시') || s.includes('약관'));
                const stepLists = Array.from(document.querySelectorAll('ul, div, section')).filter(el => {
                    const t = (el.textContent || '');
                    return t.includes('자동차보험') && t.includes('장기보험') && t.length < 400;
                }).slice(0, 5).map(el => ({
                    tag: el.tagName,
                    id: el.id,
                    cls: el.className,
                    html: el.outerHTML.slice(0, 1200),
                }));
                const tables = Array.from(document.querySelectorAll('table')).map((tbl, idx) => ({
                    idx,
                    id: tbl.id,
                    cls: tbl.className,
                    rowCount: tbl.querySelectorAll('tbody tr').length,
                    sampleRowHtml: (tbl.querySelector('tbody tr')?.outerHTML || '').slice(0, 1200),
                }));
                const downloadBtns = Array.from(document.querySelectorAll('a, button')).filter(el => {
                    const t = (el.textContent || el.getAttribute('title') || '').trim();
                    return t.includes('약관') || t.includes('상품설명서') || t.includes('사업방법서');
                }).slice(0, 10).map(el => ({
                    tag: el.tagName,
                    text: (el.textContent || '').trim(),
                    href: el.getAttribute('href'),
                    onclick: el.getAttribute('onclick'),
                    cls: el.className,
                }));
                return { scripts: scripts.slice(0, 8), stepLists, tables, downloadBtns };
            }"""
        )

        # 2단계 '장기보험' 클릭 시도 후 XHR 관찰
        clicked_step2 = await page.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll('a, button, li, label'));
                const target = els.find(el => (el.textContent || '').trim() === '장기보험');
                if (target) { target.click(); return target.outerHTML.slice(0, 300); }
                return null;
            }"""
        )
        await asyncio.sleep(3)

        # 3단계 '어린이' 또는 '종합성' 클릭 시도
        clicked_step3 = await page.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll('a, button, li, label'));
                const target = els.find(el => ['어린이', '종합성', '질병성', '상해성'].includes((el.textContent || '').trim()));
                if (target) { target.click(); return target.outerHTML.slice(0, 300); }
                return null;
            }"""
        )
        await asyncio.sleep(3)

        step4_items = await page.evaluate(
            """() => {
                const els = Array.from(document.querySelectorAll('a, button, li'));
                return els
                  .filter(el => {
                      const t = (el.textContent || '').trim();
                      return (t.includes('보험') || t.includes('굿앤굿') || t.includes('퍼펙트')) && t.length > 4 && t.length < 80;
                  })
                  .slice(0, 15)
                  .map(el => ({
                      tag: el.tagName,
                      text: (el.textContent || '').trim(),
                      onclick: el.getAttribute('onclick'),
                      href: el.getAttribute('href'),
                      cls: el.className,
                  }));
            }"""
        )

        await context.close()
        await browser.close()

    return {
        "dom_info": dom_info,
        "clicked_step2": clicked_step2,
        "clicked_step3": clicked_step3,
        "step4_items": step4_items,
        "xhr_logs": xhr_logs[-20:],
    }


if __name__ == "__main__":
    result = asyncio.run(inspect_hyundai())
    print(json.dumps(result, ensure_ascii=False, indent=2))
