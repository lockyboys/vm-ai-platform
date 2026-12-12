import Hero from "@ulixee/hero-playground";

async function probeSite(hero: Hero, name: string, url: string) {
  console.log(`\n================ [${name}] ${url} ================`);
  const xhrs: string[] = [];
  const tab = await hero.activeTab;
  tab.on("resource", (res) => {
    if (res.type === "Xhr" || res.type === "Fetch" || /\.do|\.ec|json|api/i.test(res.url)) {
      xhrs.push(`${res.type}: ${res.url}`);
    }
  });

  await hero.goto(url, { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  await hero.waitForMillis(3000);

  console.log("[네트워크 XHR/Fetch 상위 15개]:");
  [...new Set(xhrs)].slice(0, 15).forEach((x) => console.log(" ", x));

  const tables = await hero.document.querySelectorAll("table");
  const tLen = await tables.length;
  console.log("[테이블 개수]:", tLen);

  // 테이블 내 첫 5개 행 텍스트 출력
  const rows = await hero.document.querySelectorAll("table tbody tr");
  const rLen = await rows.length;
  console.log(`[테이블 행 개수]: ${rLen}`);
  for (let i = 0; i < Math.min(rLen, 5); i++) {
    const txt = ((await rows[i].textContent) ?? "").replace(/\s+/g, " ").trim();
    console.log(`  row[${i}]: ${txt.slice(0, 120)}`);
  }

  const bodyText = ((await hero.document.body?.textContent) ?? "").replace(/\s+/g, " ").trim();
  console.log("[본문 텍스트 앞 350자]:\n ", bodyText.slice(0, 350));
}

(async () => {
  const hero = new Hero({ showChrome: false });
  try {
    await probeSite(hero, "메리츠화재", "https://www.meritzfire.com/disclosure.do");
    await probeSite(hero, "KB손해보험", "https://www.kbinsure.co.kr/CG802030001.ec");
  } finally {
    await hero.close();
  }
})();
