import Hero from "@ulixee/hero-playground";

async function probeMeritzDetail(hero: Hero) {
  console.log("\n================ [메리츠화재 상품목록 진입] ================");
  await hero.goto("https://www.meritzfire.com/disclosure.do", { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  await hero.waitForMillis(2000);

  // '상품목록' 텍스트를 가진 요소 클릭
  const els = await hero.document.querySelectorAll("a, button, span");
  const len = await els.length;
  for (let i = 0; i < len; i++) {
    const t = ((await els[i].textContent) ?? "").replace(/\s+/g, " ").trim();
    if (t === "상품목록") {
      await els[i].click();
      await hero.waitForPaintingStable();
      await hero.waitForMillis(2500);
      break;
    }
  }
  console.log("이동 후 URL:", await hero.url);
  const rows = await hero.document.querySelectorAll("table tbody tr");
  const rLen = await rows.length;
  console.log("테이블 행 개수:", rLen);
  for (let i = 0; i < Math.min(rLen, 4); i++) {
    console.log(`  row[${i}]:`, ((await rows[i].textContent) ?? "").replace(/\s+/g, " ").trim().slice(0, 100));
    console.log(`  html[${i}]:`, ((await rows[i].innerHTML) ?? "").replace(/\s+/g, " ").slice(0, 220));
  }
}

async function probeKbDetail(hero: Hero) {
  console.log("\n================ [KB손해보험 상품상세 진입] ================");
  await hero.goto("https://www.kbinsure.co.kr/CG802030001.ec", { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  await hero.waitForMillis(1500);

  // 첫 번째 실제 상품 행(KB주택화재보험) 안의 링크 확인 및 클릭
  const links = await hero.document.querySelectorAll("table tbody tr td a");
  const lLen = await links.length;
  console.log("테이블 내 <a> 개수:", lLen);
  for (let i = 0; i < Math.min(lLen, 5); i++) {
    const t = ((await links[i].textContent) ?? "").replace(/\s+/g, " ").trim();
    const h = await links[i].getAttribute("href");
    const oc = await links[i].getAttribute("onclick");
    console.log(`  link[${i}]: "${t}" | href=${h} | onclick=${oc}`);
  }
  if (lLen > 0) {
    await links[0].click();
    await hero.waitForPaintingStable();
    await hero.waitForMillis(2000);
    console.log("상세 이동 후 URL:", await hero.url);
    const dLinks = await hero.document.querySelectorAll("table a, table button");
    const dLen = await dLinks.length;
    console.log("상세 페이지 테이블 내 버튼/링크 개수:", dLen);
    for (let i = 0; i < Math.min(dLen, 10); i++) {
      const t = ((await dLinks[i].textContent) ?? "").replace(/\s+/g, " ").trim();
      const h = await dLinks[i].getAttribute("href");
      const oc = await dLinks[i].getAttribute("onclick");
      if (/약관|pdf|다운/i.test(`${t} ${h ?? ""} ${oc ?? ""}`)) {
        console.log(`  [약관후보] "${t}" | href=${h} | onclick=${oc}`);
      }
    }
  }
}

(async () => {
  const hero = new Hero({ showChrome: false });
  try {
    await probeMeritzDetail(hero);
    await probeKbDetail(hero);
  } finally {
    await hero.close();
  }
})();
