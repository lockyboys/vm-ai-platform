import Hero from "@ulixee/hero-playground";

async function probeMeritzPdf(hero: Hero) {
  console.log("\n=== [1] 메리츠 상품 클릭 -> 약관 링크 확인 ===");
  await hero.goto("https://www.meritzfire.com/disclosure/product-announcement/product-list.do#!/", { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  await hero.waitForMillis(2000);

  const firstLink = await hero.document.querySelector("table tbody tr td a");
  if (firstLink) {
    await firstLink.click();
    await hero.waitForPaintingStable();
    await hero.waitForMillis(2000);
    console.log("클릭 후 URL:", await hero.url);
    const btns = await hero.document.querySelectorAll("a, button");
    const len = await btns.length;
    for (let i = 0; i < len; i++) {
      const t = ((await btns[i].textContent) ?? "").replace(/\s+/g, " ").trim();
      const h = await btns[i].getAttribute("href");
      const oc = await btns[i].getAttribute("onclick");
      if (/약관|pdf|다운/i.test(`${t} ${h ?? ""} ${oc ?? ""}`)) {
        console.log(`  [메리츠 약관] "${t}" | href=${h} | onclick=${oc}`);
      }
    }
  }
}

async function probeKbDownload(hero: Hero) {
  console.log("\n=== [2] KB손보 fileDownload 호출 네트워크/다운로드 확인 ===");
  const tab = await hero.activeTab;
  tab.on("resource", (r) => {
    if (/CG802030002|file|down|pdf/i.test(r.url) && r.request.method === "POST") {
      console.log(`  [KB POST] ${r.url} | body=${r.request.postData}`);
    }
  });
  await hero.goto("https://www.kbinsure.co.kr/CG802030001.ec", { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  const link = await hero.document.querySelector("table tbody tr td a");
  if (link) {
    await link.click();
    await hero.waitForPaintingStable();
    await hero.waitForMillis(1500);
    const dlBtns = await hero.document.querySelectorAll("a[onclick*='fileDownload']");
    const dLen = await dlBtns.length;
    for (let i = 0; i < dLen; i++) {
      const oc = (await dlBtns[i].getAttribute("onclick")) ?? "";
      if (oc.includes("'약관'")) {
        console.log("  [KB 약관 클릭]:", oc);
        await dlBtns[i].click();
        await hero.waitForMillis(2000);
        break;
      }
    }
  }
}

(async () => {
  const hero = new Hero({ showChrome: false });
  try {
    await probeMeritzPdf(hero);
    await probeKbDownload(hero);
  } finally {
    await hero.close();
  }
})();
