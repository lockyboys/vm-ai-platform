import Hero from "@ulixee/hero-playground";

(async () => {
  const hero = new Hero({ showChrome: false });
  try {
    // 1. 메리츠: disclosure.do -> 상품목록 클릭 후 첫 행 HTML 확인
    await hero.goto("https://www.meritzfire.com/disclosure.do", { timeoutMs: 30000 });
    await hero.waitForPaintingStable();
    await hero.waitForMillis(1500);
    const els = await hero.document.querySelectorAll("a, button, span");
    for (let i = 0; i < await els.length; i++) {
      if (((await els[i].textContent) ?? "").trim() === "상품목록") {
        await els[i].click();
        await hero.waitForPaintingStable();
        await hero.waitForMillis(2500);
        break;
      }
    }
    const mRows = await hero.document.querySelectorAll("table tbody tr");
    console.log("=== [메리츠 첫 행 개수]:", await mRows.length);
    if ((await mRows.length) > 1) {
      console.log("[메리츠 row[1] HTML]:\n", ((await mRows[1].innerHTML) ?? "").replace(/\s+/g, " ").slice(0, 700));
    }

    // 2. KB손보: CG802030002.ec 상세에서 fileDownload 함수 원문 출력
    await hero.goto("https://www.kbinsure.co.kr/CG802030001.ec", { timeoutMs: 30000 });
    await hero.waitForPaintingStable();
    const kLink = await hero.document.querySelector("table tbody tr td a");
    if (kLink) {
      await kLink.click();
      await hero.waitForPaintingStable();
      await hero.waitForMillis(1500);
      const fnSrc = await hero.getJsValue("typeof fileDownload === 'function' ? fileDownload.toString() : 'NOT_FOUND'");
      console.log("\n=== [KB손보 fileDownload 함수] ===\n", fnSrc);
      const sampleOc = await hero.document.querySelector("a[onclick*='fileDownload']");
      console.log("[KB손보 onclick 예시]:", sampleOc ? await sampleOc.getAttribute("onclick") : "없음");
    }
  } finally {
    await hero.close();
  }
})();
