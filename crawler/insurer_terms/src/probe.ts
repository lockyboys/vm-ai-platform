/**
 * probe.ts — Ulixee Hero 패시브 프로브 (일반 공개 URL)
 *
 * 사용: npx tsx src/probe.ts <URL> [waitMs] [timeoutMs]
 * 출력: 표준출력에 JSON 한 개 (Python MCP 도구 crawler_probe 가 읽음)
 *
 * 하는 일 (읽기 전용):
 *  - 페이지를 한 번 열고, 렌더링이 안정될 때까지 기다린 뒤 관찰만 한다.
 *  - 클릭·입력·폼 제출·로그인 시도를 하지 않는다.
 *  - 최종 URL, 상태코드, 제목, 제목 태그, iframe·표·링크 구조, 페이지네이션 후보,
 *    XHR/Fetch 요청 목록(목록 API 후보 포함), 로그인·CAPTCHA·차단 징후를 보고한다.
 *  - 쿼리스트링의 token/key/session/auth 값은 가린다. 쿠키·인증 헤더는 기록하지 않는다.
 */
import Hero from '@ulixee/hero-playground';

/** 민감해 보이는 쿼리 값 가리기 */
function redact(u: string): string {
  return u.replace(/([?&](?:token|key|session|auth|sid|code|password)[^=]*=)[^&#]*/gi, '$1REDACTED');
}

/** 인자 검증: http/https 만 허용 */
function parseArgs(): { url: string; waitMs: number; timeoutMs: number } {
  const [url, waitRaw, timeoutRaw] = process.argv.slice(2);
  if (!url || !/^https?:\/\//i.test(url)) throw new Error('URL 은 http:// 또는 https:// 로 시작해야 합니다');
  const waitMs = Math.min(Math.max(Number(waitRaw ?? 3000) || 3000, 0), 15000);
  const timeoutMs = Math.min(Math.max(Number(timeoutRaw ?? 45000) || 45000, 5000), 120000);
  return { url, waitMs, timeoutMs };
}

/** JSON 응답의 모양 요약: 최상위 키, 처음 발견한 배열 경로·길이·항목 키 (목록 API 후보 판별용) */
function shapeOf(json: unknown): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  if (json && typeof json === 'object' && !Array.isArray(json)) out.topKeys = Object.keys(json).slice(0, 15);
  // 너비 우선으로 첫 번째 '객체 배열' 찾기 (깊이 5 제한)
  const queue: Array<[unknown, string, number]> = [[json, '$', 0]];
  while (queue.length) {
    const [node, p, d] = queue.shift()!;
    if (Array.isArray(node)) {
      if (node.length && node[0] && typeof node[0] === 'object') {
        out.listPath = p;
        out.listLength = node.length;
        out.itemKeys = Object.keys(node[0] as object).slice(0, 25);
        break;
      }
    } else if (node && typeof node === 'object' && d < 5) {
      for (const [k, v] of Object.entries(node)) queue.push([v, `${p}.${k}`, d + 1]);
    }
  }
  return out;
}

async function main(): Promise<void> {
  const { url, waitMs, timeoutMs } = parseArgs();
  const report: Record<string, unknown> = { targetUrl: redact(url), startedAt: new Date().toISOString() };
  const hero = new Hero({ showChrome: false, locale: 'ko-KR', timezoneId: 'Asia/Seoul' });
  try {
    // 1) 열기 + 렌더 안정 대기
    const nav = await hero.goto(url, { timeoutMs });
    report.statusCode = await nav.response.statusCode;
    await hero.waitForPaintingStable({ timeoutMs }).catch(() => (report.paintingStable = false));
    await new Promise((r) => setTimeout(r, waitMs)); // 비동기 목록 호출이 끝나도록 추가 대기
    report.finalUrl = redact(await hero.url);
    report.title = await hero.document.title;

    // 2) DOM 구조 (개수는 상한을 두고 읽는다)
    const texts = async (sel: string, max: number) => {
      const out: string[] = [];
      for (const n of await hero.querySelectorAll(sel)) {
        if (out.length >= max) break;
        const t = ((await n.textContent) ?? '').replace(/\s+/g, ' ').trim();
        if (t) out.push(t.slice(0, 80));
      }
      return out;
    };
    const count = async (sel: string) => (await hero.querySelectorAll(sel).length) as number;
    report.headings = await texts('h1, h2, h3', 20);
    report.dom = {
      iframes: await count('iframe'),
      forms: await count('form'),
      tables: await count('table'),
      tableRows: await count('table tbody tr'),
      links: await count('a[href]'),
      jsVoidLinks: await count('a[href^="javascript"]'),
      buttons: await count('button'),
      dialogs: await count('[role="dialog"], dialog, .modal, .layer-pop'),
      tabs: await count('[role="tab"]'),
      paginationContainers: await count('[class*="pagin"], [class*="paging"], nav[aria-label*="page" i]'),
    };
    report.paginationLabels = await texts('[class*="pagin"] a, [class*="pagin"] button, [class*="paging"] a, [class*="paging"] button', 15);

    // 3) 네트워크: 문서·XHR·Fetch 요청 (브라우저가 스스로 보낸 것만)
    const resources = [
      ...(await hero.activeTab.findResources({ type: 'Document' })),
      ...(await hero.activeTab.findResources({ type: 'XHR' })),
      ...(await hero.activeTab.findResources({ type: 'Fetch' })),
    ];
    const net: Array<Record<string, unknown>> = [];
    for (const r of resources.slice(0, 60)) {
      const entry: Record<string, unknown> = {
        type: r.type,
        method: r.request.method,
        url: redact(r.url),
        status: await r.response.statusCode,
      };
      // XHR/Fetch 응답이 JSON 이면 모양만 요약 (본문 전체는 저장하지 않음)
      if (r.type !== 'Document' && net.filter((e) => e.json).length < 15) {
        try {
          const text = await r.text;
          if (text && text.length < 5_000_000 && /^\s*[{[]/.test(text)) entry.json = shapeOf(JSON.parse(text));
        } catch { /* JSON 아님 또는 본문 없음 */ }
      }
      net.push(entry);
    }
    report.network = net;
    report.listApiCandidates = net.filter((e) => (e.json as any)?.listLength > 0).map((e) => ({
      method: e.method, url: e.url, listPath: (e.json as any).listPath,
      listLength: (e.json as any).listLength, itemKeys: (e.json as any).itemKeys,
    }));

    // 4) 로그인·CAPTCHA·차단 징후 (판별만 하고 아무것도 우회하지 않음)
    const bodyText = ((await hero.document.body.textContent) ?? '').slice(0, 20000);
    const signals: string[] = [];
    const st = Number(report.statusCode);
    if ([401, 403, 407, 423, 429].includes(st)) signals.push(`http_${st}`);
    if (/captcha|recaptcha|hcaptcha|자동입력 방지|로봇이 아닙니다/i.test(bodyText)) signals.push('captcha');
    if (/access denied|요청이 차단|접근이 제한|blocked/i.test(bodyText)) signals.push('blocked_text');
    if ((await count('input[type="password"]')) > 0) signals.push('login_form');
    report.challengeSignals = signals;

    // 5) 렌더링 방식 추정: 초기 HTML 의 본문 텍스트 길이 vs 렌더 후 길이
    const docRes = resources.find((r) => r.type === 'Document');
    const initialHtml = docRes ? await docRes.text.catch(() => '') : '';
    const initialText = initialHtml.replace(/<script[\s\S]*?<\/script>|<style[\s\S]*?<\/style>|<[^>]+>/g, ' ').replace(/\s+/g, ' ').length;
    report.rendering = {
      initialHtmlTextLength: initialText,
      renderedTextLength: bodyText.replace(/\s+/g, ' ').length,
      guess: initialText < 500 && bodyText.length > 2000 ? 'CSR/SPA'
        : (report.listApiCandidates as unknown[]).length > 0 ? 'hybrid (API로 목록 로드)' : 'SSR',
    };
    report.ok = true;
  } catch (e) {
    report.ok = false;
    report.error = String(e).slice(0, 500);
  } finally {
    report.finishedAt = new Date().toISOString();
    await hero.close().catch(() => undefined);
  }
  process.stdout.write(JSON.stringify(report) + '\n');
}

main().catch((e) => {
  process.stdout.write(JSON.stringify({ ok: false, error: String(e).slice(0, 500) }) + '\n');
  process.exitCode = 1;
});
