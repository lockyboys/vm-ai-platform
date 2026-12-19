import { normalizeContentType, waitForCapturedPdfUrl, partitionTermByPdfUrl, logCaptureSummary, type FailedTermRecord } from './pdf_url_capture';
import Hero from '@ulixee/hero-playground';
import * as fs from 'node:fs';
import * as path from 'node:path';

const BASE_OUTPUT = path.resolve(__dirname, 'output');
const DELAY_MS = 1200;
const EXCLUDE_KW_TERMS_ONLY = ['사업방법서', '사용방법서', '상품요약서', '요약서', '핵심설명서', '상품설명서'];
const DOC_TYPE_KW = ['약관', '상품설명서', '핵심설명서', '상품요약서', '요약서', '사업방법서', '사용방법서'];

interface TermItem {
  insurerId: 'meritz' | 'kb' | 'hyundai';
  insurerName: string;
  productName: string;
  saleStatus?: 'selling' | 'discontinued';
  startDate?: string;
  endDate?: string;
  docType?: string;
  title: string;
  pdfUrl: string;
  localPath?: string;
  bytes?: number;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const cleanName = (s: string) => s.replace(/[\\/:*?"<>|\r\n]+/g, '_').replace(/\s+/g, ' ').trim().slice(0, 80);
const isExcluded = (s: string, docTypesMode: 'all' | 'terms' = 'terms') =>
  docTypesMode === 'all' ? false : EXCLUDE_KW_TERMS_ONLY.some((k) => s.includes(k));
type DocCategoryFolder = '약관' | '상품설명서' | '핵심설명서' | '상품요약서' | '사업방법';

const classifyDocType = (label: string): DocCategoryFolder => {
  const normalized = (label || '').replace(/\s+/g, '');
  if (normalized.includes('핵심설명서')) return '핵심설명서';
  if (normalized.includes('상품설명서') || normalized.includes('설명서')) return '상품설명서';
  if (normalized.includes('상품요약서') || normalized.includes('요약서')) return '상품요약서';
  if (normalized.includes('사업방법서') || normalized.includes('사용방법서') || normalized.includes('사업방법')) return '사업방법';
  return '약관';
};

async function getCookies(hero: Hero): Promise<string> {
  const tab = await hero.activeTab;
  return (await tab.cookieStorage.getItems()).map((c) => `${c.name}=${c.value}`).join('; ');
}

async function fetchPdf(url: string, cookie: string, referer: string) {
  const res = await fetch(url, {
    headers: { Cookie: cookie, Referer: referer, 'User-Agent': 'Mozilla/5.0 Chrome/120.0.0.0' },
    signal: AbortSignal.timeout(300000),
  });
  const buf = Buffer.from(await res.arrayBuffer());
  const ok = buf.length >= 4 && buf[0] === 0x25 && buf[1] === 0x50 && buf[2] === 0x44 && buf[3] === 0x46;
  return { ok, status: res.status, buf: ok ? buf : undefined };
}

async function crawlMeritz(hero: Hero, limit: number, download: boolean) {
  const listUrl = 'https://www.meritzfire.com/disclosure/product-announcement/product-list.do#!/';
  const outDir = path.join(BASE_OUTPUT, 'meritz');
  const pdfDir = path.join(outDir, 'pdfs');
  fs.mkdirSync(pdfDir, { recursive: true });

  let dlUrl: string | null = null;
  const tab = await hero.activeTab;
  tab.on('resource', async (r) => {
    if (!r.url.includes('/hp/fileDownload.do')) return;
    if (r.request.method === 'GET') dlUrl = r.url;
    else if (r.request.method === 'POST' && !dlUrl) {
      const pd = (await r.request.postData)?.toString() ?? '';
      if (pd.includes('path=')) dlUrl = `https://www.meritzfire.com/hp/fileDownload.do?${pd.replace(/(^|&)check=Y(&|$)/, '$1check=N$2')}`;
    }
  });

  await hero.goto(listUrl, { timeoutMs: 30000 });
  for (let i = 0; i < 30; i++) {
    if ((await hero.getJsValue(`document.querySelectorAll('table tbody tr a.btn_file').length`)) > 0) break;
    await hero.waitForMillis(500);
  }

  const rows: Array<{ idx: number; name: string; sDate: string; eDate: string }> = await hero.getJsValue(`(() => {
    return Array.from(document.querySelectorAll('table tbody tr')).map((tr, idx) => {
      const tds = tr.querySelectorAll('td');
      const name = tds[0] ? (tds[0].textContent || '').replace(/\\s+/g, ' ').trim() : '';
      const hasTerm = Array.from(tr.querySelectorAll('a.btn_file')).some(a => {
        const t = a.textContent || '';
        return t.includes('약관') && !t.includes('사업방법서') && !t.includes('사용방법서') && !t.includes('요약서');
      });
      return hasTerm && name ? { idx, name, sDate: tds[1]?.textContent?.trim() || '', eDate: tds[2]?.textContent?.trim() || '' } : null;
    }).filter(Boolean);
  })()`);

  const target = limit > 0 ? rows.slice(0, limit) : rows;
  console.log(`[meritz] 전체 ${rows.length}건 중 ${target.length}건 처리`);
  // getCookies()의 JavascriptReady 대기가 타임아웃 나도 document.cookie로 폴백해 진행
    const cookie = await getCookies(hero).catch(async () =>
      String((await hero.getJsValue('document.cookie').catch(() => '')) ?? '')
    );
  const results: TermItem[] = [];
  const failedItems: FailedTermRecord[] = [];

  for (let i = 0; i < target.length; i++) {
    const r = target[i];
    if (isExcluded(r.name)) continue;
    const fname = `${String(i + 1).padStart(3, '0')}_${cleanName(r.name)}_약관.pdf`;
    const savePath = path.join(pdfDir, fname);

    if (download && fs.existsSync(savePath) && fs.statSync(savePath).size > 1000) {
      results.push({ insurerId: 'meritz', insurerName: '메리츠화재', productName: r.name, startDate: r.sDate, endDate: r.eDate, title: `${r.name}_약관`, pdfUrl: 'cached', localPath: savePath, bytes: fs.statSync(savePath).size });
      continue;
    }

    try {
      dlUrl = null;
      await hero.getJsValue(`(() => { const tr = document.querySelectorAll('table tbody tr')[${r.idx}]; const b = tr && Array.from(tr.querySelectorAll('a.btn_file')).find(a => (a.textContent || '').includes('약관')); if (b) b.click(); })()`);
      for (let w = 0; w < 24 && !dlUrl; w++) await hero.waitForMillis(250);

      const item: TermItem = { insurerId: 'meritz', insurerName: '메리츠화재', productName: r.name, startDate: r.sDate, endDate: r.eDate, title: `${r.name}_약관`, pdfUrl: dlUrl ?? '' };
      if (download && dlUrl) {
        const res = await fetchPdf(dlUrl, cookie, listUrl);
        if (res.status === 401 || res.status === 403 || res.status === 429) throw new Error(`HTTP ${res.status} 차단`);
        if (res.ok && res.buf) {
          fs.writeFileSync(savePath, res.buf);
          item.localPath = savePath;
          item.bytes = res.buf.length;
          console.log(`  [meritz] (${i + 1}/${target.length}) 저장: ${fname} (${res.buf.length} bytes)`);
        } else console.warn(`  [meritz] (${i + 1}/${target.length}) PDF 아님 (status=${res.status}): ${r.name}`);
        await sleep(DELAY_MS);
      }
      results.push(item);
    } catch (e: any) {
      if (String(e?.message).includes('차단')) throw e;
      console.warn(`  [meritz] (${i + 1}/${target.length}) 스킵:`, e?.message ?? e);
    }
    if ((i + 1) % 20 === 0) fs.writeFileSync(path.join(outDir, 'terms.json'), JSON.stringify(results, null, 2), 'utf-8');
  }
  fs.writeFileSync(path.join(outDir, 'terms.json'), JSON.stringify(results, null, 2), 'utf-8');
}

async function crawlKb(hero: Hero, limit: number, download: boolean) {
  const listUrl = 'https://www.kbinsure.co.kr/CG802030001.ec';
  const outDir = path.join(BASE_OUTPUT, 'kb');
  const pdfDir = path.join(outDir, 'pdfs');
  fs.mkdirSync(pdfDir, { recursive: true });

  await hero.goto(listUrl, { timeoutMs: 30000 });
  await hero.waitForPaintingStable();
  await hero.waitForMillis(1500);

  const total: number = await hero.getJsValue(`document.querySelectorAll('table tbody tr td a').length`);
  const target = limit > 0 ? Math.min(limit, total) : total;
  console.log(`[kb] 전체 ${total}건 중 ${target}건 처리`);
  const cookie = await getCookies(hero).catch(async () => String((await hero.getJsValue('document.cookie').catch(() => '')) ?? ''));
  const results: TermItem[] = [];
  const seen = new Set<string>();

  for (let i = 0; i < target; i++) {
    if (i > 0) { await hero.goto(listUrl, { timeoutMs: 30000 }); await hero.waitForPaintingStable(); await hero.waitForMillis(1000); }
    const links = await hero.document.querySelectorAll('table tbody tr td a');
    const name = ((await links[i].textContent) ?? '').replace(/\s+/g, ' ').trim();
    await links[i].click();
    await hero.waitForPaintingStable();
    await hero.waitForMillis(1200);

    const pdfs: Array<{ href: string; alt: string; text: string }> = await hero.getJsValue(`Array.from(document.querySelectorAll('a[href*="CG802030003.ec"]')).map(a => ({ href: a.getAttribute('href') || '', alt: a.querySelector('img')?.getAttribute('alt') || '', text: (a.textContent || '').trim() }))`);
    for (const t of pdfs.filter((l) => (/_1\.pdf/i.test(l.href) || l.alt.includes('약관') || l.text.includes('약관')) && !isExcluded(l.alt + l.text) && !/_[234]\.pdf/i.test(l.href))) {
      const fullUrl = t.href.startsWith('http') ? t.href : new URL(t.href, 'https://www.kbinsure.co.kr').toString();
      if (seen.has(fullUrl)) continue;
      seen.add(fullUrl);
      const fname = `${String(results.length + 1).padStart(3, '0')}_${cleanName(name)}_약관.pdf`;
      const savePath = path.join(pdfDir, fname);
      const item: TermItem = { insurerId: 'kb', insurerName: 'KB손해보험', productName: name, title: `${name} 약관`, pdfUrl: fullUrl };

      if (download && fs.existsSync(savePath) && fs.statSync(savePath).size > 1000) {
        item.localPath = savePath; item.bytes = fs.statSync(savePath).size; results.push(item); continue;
      }
      if (download) {
        try {
          const res = await fetchPdf(fullUrl, cookie, 'https://www.kbinsure.co.kr/CG802030002.ec');
          if (res.status === 401 || res.status === 403 || res.status === 429) throw new Error(`HTTP ${res.status} 차단`);
          if (res.ok && res.buf) {
            fs.writeFileSync(savePath, res.buf);
            item.localPath = savePath; item.bytes = res.buf.length;
            console.log(`  [kb] (${results.length + 1}) 저장: ${fname} (${res.buf.length} bytes)`);
          }
          await sleep(DELAY_MS);
        } catch (e: any) {
          if (String(e?.message).includes('차단')) throw e;
          console.warn(`  [kb] 스킵:`, e?.message ?? e);
        }
      }
      results.push(item);
    }
  }
  fs.writeFileSync(path.join(outDir, 'terms.json'), JSON.stringify(results, null, 2), 'utf-8');
}

/**
 * 목적: 현대해상 보험상품공시실(menuId=100932)에서 판매 중인 상품과 판매 중지 상품의 전체 문서(약관·설명서·요약서·사업방법서 등) PDF를 수집한다.
 * 입력: hero(브라우저 인스턴스), limit(최대 수집 건수, 0=전체), download(PDF 저장 여부), saleStatusMode('all'|'selling'|'discontinued'), docTypesMode('all'|'terms')
 * 주의: 동일 상품명이 개정 이력(판매개시일~판매중지일) 및 문서유형별로 여러 건 존재하므로 파일명에 기간과 문서유형을 포함해 덮어쓰기를 방지한다.
 */
async function crawlHyundai(
  hero: Hero,
  limit: number,
  download: boolean,
  saleStatusMode: 'all' | 'selling' | 'discontinued' = 'all',
  docTypesMode: 'all' | 'terms' = 'all',
) {
  // crawlHyundai 전용 실패 레코드 목록 (빈 pdfUrl 격리용)
  const failedItems: FailedTermRecord[] = [];
  const listUrl = 'https://www.hi.co.kr/serviceAction.do?menuId=100932';
  const outDir = path.join(BASE_OUTPUT, 'hyundai');
  const pdfDir = path.join(outDir, 'pdfs');
  const ckptPath = path.join(outDir, 'checkpoint.json');
  fs.mkdirSync(pdfDir, { recursive: true });

  const doneKeys = new Set<string>(
    fs.existsSync(ckptPath) ? JSON.parse(fs.readFileSync(ckptPath, 'utf-8')) : [],
  );
  const termsPath = path.join(outDir, 'terms.json');
  const results: TermItem[] = fs.existsSync(termsPath)
    ? JSON.parse(fs.readFileSync(termsPath, 'utf-8'))
    : [];
  // 이전 실행에서 PDF 다운로드 없이(localPath 미존재) 기록된 항목은 재수집할 수 있게 정리한다.
  const downloadedKeys = new Set<string>(
    results.filter((x) => x.localPath && fs.existsSync(x.localPath)).map((x) => `${x.saleStatus ?? 'selling'}__${x.productName}__${(x.startDate ?? '').replace(/\./g, '') || 'nodate'}__${(x.endDate ?? '').replace(/\./g, '') || '현재'}__${x.docType ?? '약관'}`),
  );

  let dlUrl: string | null = null;
  let ajaxSeq = 0;
  let lastAjaxMeta: { tranId?: string; status?: number; topKeys?: string[] } = {};
  const tab = await hero.activeTab;
  tab.on('resource', async (r) => {
    // 약관 PDF 또는 파일 다운로드 엔드포인트 후킹 (HTML/JS 제외)
    const ct = normalizeContentType(r.response?.headers?.['content-type']);
    if (/\.pdf(\?|$)|FileActionServlet|fileDownload|download/i.test(r.url) || /application\/pdf/i.test(ct)) {
      dlUrl = r.url;
      return;
    }
    if (r.url.includes('/ajax.xhi') && r.request.method === 'POST') {
      // 모든 POST /ajax.xhi 중 HHCA0310M26S 응답은 전체 JSON 출력
      try {
        const peekBody = await r.response.json;
        const peekMsg = Array.isArray(peekBody?.messages) ? peekBody.messages[0] : undefined;
        if (peekMsg?.tranId === 'HHCA0310M26S') {
          const apnflId = peekBody?.data?.apnflId;
          const savPath = peekBody?.data?.savPath;
          const savFileNm = peekBody?.data?.savFileNm;
          const flExts = peekBody?.data?.flExts || 'pdf';
          // bizCommon.js 공식 규칙: /FileActionServlet/download/0/{파일경로}/{확장자포함물리파일명}
          if (savPath && savFileNm) {
            const cleanPath = String(savPath).replace(/^\/+/, '').replace(/\/+$/, '');
            const cleanName = encodeURIComponent(`${savFileNm}.${flExts}`);
            dlUrl = `https://www.hi.co.kr/FileActionServlet/download/0/${cleanPath}/${cleanName}`;
          }
        }
      } catch {}
      ajaxSeq += 1;
      try {
        const body = await r.response.json;
        const msg = Array.isArray(body?.messages) ? body.messages[0] : undefined;
        lastAjaxMeta = {
          tranId: msg?.tranId,
          status: r.response?.statusCode,
          topKeys: body && typeof body === 'object' ? Object.keys(body) : [],
        };
        // awardList가 아닌 모든 /ajax.xhi 응답에서 배열 키와 파일 ID 후보 출력
        if (body?.data && typeof body.data === 'object') {
          const dataKeys = Object.keys(body.data);
          const arrKeys = dataKeys.filter((k) => Array.isArray(body.data[k]) && body.data[k].length > 0 && k !== 'awardList' && k !== 'basYyList');
          if (arrKeys.length > 0) {
            const firstKey = arrKeys[0];
            // [DIAG_AJAX] 진단 로그 제거됨
          }
        }
      } catch {
        lastAjaxMeta = { status: r.response?.statusCode };
      }
    }
  });

  const waitForAjaxOrDom = async (prevSeq: number, maxWaitMs = 3000) => {
    const start = Date.now();
    while (Date.now() - start < maxWaitMs) {
      if (ajaxSeq > prevSeq) break;
      await hero.waitForMillis(150);
    }
    await hero.waitForMillis(250);
  };

  const targetStatuses: Array<{ mode: 'selling' | 'discontinued'; label: string }> =
    saleStatusMode === 'selling'
      ? [{ mode: 'selling', label: '판매 중인 상품' }]
      : saleStatusMode === 'discontinued'
        ? [{ mode: 'discontinued', label: '판매 중지 상품' }]
        : [
            { mode: 'selling', label: '판매 중인 상품' },
            { mode: 'discontinued', label: '판매 중지 상품' },
          ];

  for (const statusTarget of targetStatuses) {
    if (limit > 0 && (results.length + failedItems.length) >= limit) break;
    await hero.goto(listUrl, { timeoutMs: 60000 });
    // waitForPaintingStable()은 백그라운드 폴링이 있는 공시실 페이지에서 멈출 수 있어 DOM 요소 출현으로 대기한다.
    for (let w = 0; w < 30; w++) {
      if ((await hero.getJsValue(`document.querySelectorAll('#div_insCat button.lv2, button.lv2, table tbody tr').length`)) > 0) break;
      await hero.waitForMillis(500);
    }
    await hero.waitForMillis(1200);
    const cookie = await getCookies(hero).catch(async () => String((await hero.getJsValue('document.cookie').catch(() => '')) ?? ''));

    // 새 창(window.open)으로 열리는 PDF/미리보기 URL을 팝업 없이 즉시 포착하도록 훅 설치
    await hero.getJsValue(`(() => {
      window.__capturedPdfUrls = [];
      if (!window.__spsOpenPatched) {
        window.__spsOpenPatched = true;
        const origOpen = window.open;
        window.open = function(u) {
          if (u) window.__capturedPdfUrls.push(String(u));
          return null;
        };
        window.__origOpen = origOpen;
      }
    })()`);

    // 1단계: '판매 중인 상품' 또는 '판매 중지 상품' 필터 클릭
    // 주의: hero.getJsValue 문자열은 브라우저 JS 컨텍스트에서 실행되므로 TypeScript 타입 단언을 쓰지 않는다.
    await hero.getJsValue(`(() => {
      const els = Array.from(document.querySelectorAll('a, button, label, input[type="radio"]'));
      const target = els.find(el => (el.textContent || '').includes(${JSON.stringify(statusTarget.label)}));
      if (target && typeof target.click === 'function') target.click();
    })()`);
    await hero.waitForMillis(1000);

    // 2~4단계: 현대해상 공시실 계단식 UI(2 보험종류 lv2 -> 3 보험유형 lv3 -> 4 상품명) 순회
    // 주의: 각 단계 버튼이 없는 페이지에서는 [null] 1회 순회로 폴백해 기존 테이블 스캔을 유지한다.
    const visitedSignatures = new Set<string>();
    const lv2Items: Array<{ idx: number; label: string }> = await hero.getJsValue(`(() => {
      const btns = Array.from(document.querySelectorAll('#div_insCat button.lv2, button.lv2'))
        .filter(el => el.offsetParent !== null);
      return btns.map((el, idx) => ({ idx, label: (el.textContent || '').replace(/\\s+/g, ' ').trim() }));
    })()`);
    const lv2Loop = lv2Items.length > 0 ? lv2Items : [{ idx: -1, label: 'default' }];

    for (const lv2 of lv2Loop) {
      if (limit > 0 && (results.length + failedItems.length) >= limit) break;
      if (lv2.idx >= 0) {
        const seqBeforeLv2 = ajaxSeq;
        await hero.getJsValue(`(() => {
          const btns = Array.from(document.querySelectorAll('#div_insCat button.lv2, button.lv2'))
            .filter(el => el.offsetParent !== null);
          const b = btns[${lv2.idx}];
          if (b && typeof b.click === 'function') b.click();
        })()`);
        await waitForAjaxOrDom(seqBeforeLv2);
      }

      const lv3Items: Array<{ idx: number; label: string }> = await hero.getJsValue(`(() => {
        const btns = Array.from(document.querySelectorAll('button.lv3'))
          .filter(el => el.offsetParent !== null);
        return btns.map((el, idx) => ({ idx, label: (el.textContent || '').replace(/\\s+/g, ' ').trim() }));
      })()`);
      const lv3Loop = lv3Items.length > 0 ? lv3Items : [{ idx: -1, label: 'default' }];

      for (const lv3 of lv3Loop) {
        if (limit > 0 && (results.length + failedItems.length) >= limit) break;
        if (lv3.idx >= 0) {
          const seqBeforeLv3 = ajaxSeq;
          await hero.getJsValue(`(() => {
            const btns = Array.from(document.querySelectorAll('button.lv3'))
              .filter(el => el.offsetParent !== null);
            const b = btns[${lv3.idx}];
            if (b && typeof b.click === 'function') b.click();
          })()`);
          await waitForAjaxOrDom(seqBeforeLv3);
        }

        const lv4Items: Array<{ idx: number; label: string }> = await hero.getJsValue(`(() => {
          const selectors = 'button.lv4, #div_insPrd button, #div_insPrd a, [id*="Prd"] button, [id*="prd"] button, [id*="Goods"] button';
          const btns = Array.from(document.querySelectorAll(selectors))
            .filter(el => el.offsetParent !== null && (el.textContent || '').trim().length > 0);
          return btns.map((el, idx) => ({ idx, label: (el.textContent || '').replace(/\\s+/g, ' ').trim() }));
        })()`);
        const lv4Loop = lv4Items.length > 0 ? lv4Items : [{ idx: -1, label: '' }];

        for (const lv4 of lv4Loop) {
          if (limit > 0 && (results.length + failedItems.length) >= limit) break;
          if (lv4.idx >= 0) {
            const seqBeforeLv4 = ajaxSeq;
            await hero.getJsValue(`(() => {
              const selectors = 'button.lv4, #div_insPrd button, #div_insPrd a, [id*="Prd"] button, [id*="prd"] button, [id*="Goods"] button';
              const btns = Array.from(document.querySelectorAll(selectors))
                .filter(el => el.offsetParent !== null && (el.textContent || '').trim().length > 0);
              const b = btns[${lv4.idx}];
              if (b && typeof b.click === 'function') b.click();
            })()`);
            await waitForAjaxOrDom(seqBeforeLv4);
          }

          let pageNo = 1;
          while (true) {
            if (limit > 0 && (results.length + failedItems.length) >= limit) break;
      const rows: Array<{
        idx: number;
        name: string;
        sDate: string;
        eDate: string;
        buttons: Array<{ btnIdx: number; label: string; directUrl: string }>;
      }> = await hero.getJsValue(`(() => {
        const kws = ${JSON.stringify(DOC_TYPE_KW)};
        const urlRe = /(?:https?:\\/\\/[^\\s'"()]+|\\/FileActionServlet\\/[^\\s'"()]+|\\/[^\\s'"()]+\\.pdf(?:\\?[^\\s'"()]*)?)/i;
        return Array.from(document.querySelectorAll('table tbody tr')).map((tr, idx) => {
          const tds = tr.querySelectorAll('td');
          const name = tds[0] ? (tds[0].textContent || '').replace(/\\s+/g, ' ').trim() : '';
          const sDate = tds[1] ? (tds[1].textContent || '').trim() : '';
          const eDate = tds[2] ? (tds[2].textContent || '').trim() : '';
          const buttons = Array.from(tr.querySelectorAll('a, button'))
            .map((el, btnIdx) => {
              const attrs = [
                el.getAttribute('href') || '',
                el.getAttribute('onclick') || '',
                el.getAttribute('data-url') || '',
                el.getAttribute('data-file') || '',
              ].join(' ');
              const m = attrs.match(urlRe);
              return {
                btnIdx,
                label: (el.textContent || el.getAttribute('title') || el.getAttribute('alt') || '').replace(/\\s+/g, ' ').trim(),
                directUrl: m ? m[0] : '',
              };
            })
            .filter(b => b.label && kws.some(kw => b.label.includes(kw)));
          return buttons.length > 0 && name ? { idx, name, sDate, eDate, buttons } : null;
        }).filter(Boolean);
      })()`);

      const pageSig = `${lv2.label}|${lv3.label}|${lv4.label}||` + rows.map((r) => `${r.name}|${r.sDate}|${r.eDate}`).join('||');
      if (!pageSig || visitedSignatures.has(pageSig)) break;
      visitedSignatures.add(pageSig);

      const ajaxInfo = lastAjaxMeta.tranId ? ` tranId=${lastAjaxMeta.tranId}` : '';
      console.log(`[hyundai:${statusTarget.mode}:${lv2.label}/${lv3.label}/${lv4.label || '-'}:p${pageNo}] 탐색 행 ${rows.length}건 (docTypes=${docTypesMode}${ajaxInfo})`);
      for (const r of rows) {
        if (limit > 0 && (results.length + failedItems.length) >= limit) break;
        const effectiveName = lv4.label && r.name.length < 4 ? lv4.label : r.name;
        if (isExcluded(effectiveName, docTypesMode)) continue;

        const sKey = r.sDate.replace(/\./g, '') || 'nodate';
        const eKey = r.eDate.replace(/\./g, '') || '현재';

        for (const btn of r.buttons) {
          if (limit > 0 && (results.length + failedItems.length) >= limit) break;
          if (isExcluded(btn.label, docTypesMode)) continue;
          if (docTypesMode === 'terms' && !btn.label.includes('약관')) continue;

          const docType = classifyDocType(btn.label);
          const uniqKey = `${statusTarget.mode}__${effectiveName}__${sKey}__${eKey}__${docType}__${btn.btnIdx}`;
          const dlKey = `${statusTarget.mode}__${effectiveName}__${sKey}__${eKey}__${docType}`;
          if (doneKeys.has(uniqKey) && (!download || downloadedKeys.has(dlKey))) continue;

          const subDir = path.join(pdfDir, statusTarget.mode, docType);
          fs.mkdirSync(subDir, { recursive: true });
          const fname = `${statusTarget.mode}__${cleanName(effectiveName)}__${sKey}_${eKey}__${cleanName(docType)}.pdf`;
          const savePath = path.join(subDir, fname);

          try {
            dlUrl = btn.directUrl ? new URL(btn.directUrl, 'https://www.hi.co.kr').href : null;
            if (!dlUrl) {
              const diagOuter = await hero.getJsValue(`(() => {
                window.__capturedPdfUrls = [];
                const tr = document.querySelectorAll('table tbody tr')[${r.idx}];
                const btns = tr ? Array.from(tr.querySelectorAll('a, button')) : [];
                const targetBtn = btns[${btn.btnIdx}];
                window.__diagClick = [];
                // form.submit 훅 설치 (중복 설치 방지)
                if (!window.__diagSubmitPatched) {
                  window.__diagSubmitPatched = true;
                  const origSubmit = HTMLFormElement.prototype.submit;
                  HTMLFormElement.prototype.submit = function() {
                    window.__diagClick.push({ type: 'form.submit', action: this.action, method: this.method });
                    return origSubmit.apply(this, arguments);
                  };
                }
                const html = targetBtn ? targetBtn.outerHTML : '(no button)';
                // data-* 속성 및 부모 tr 속성 확인
                const trData = tr ? Object.assign({}, tr.dataset || {}) : {};
                if (targetBtn && typeof targetBtn.click === 'function') targetBtn.click();
                // 버튼에 바인딩된 jQuery 이벤트, 전역 linkPdf 여부, 부모 행 텍스트 확인
                const jqEvents = (window.jQuery && targetBtn && window.jQuery._data)
                  ? Object.keys((window.jQuery._data(targetBtn, 'events') || {}))
                  : [];
                const linkPdfFn = typeof window.linkPdf === 'function' ? window.linkPdf.toString() : null;
                return {
                  html,
                  trData,
                  captured: window.__capturedPdfUrls,
                  diagClick: window.__diagClick,
                  jqEvents,
                  hasLinkPdf: typeof window.linkPdf,
                  linkPdfFn,
                  cbFn: typeof window.callback_HHCA0310M26S === 'function' ? window.callback_HHCA0310M26S.toString().slice(0, 300) : null,
                  scriptUuidHits: (document.body.innerHTML.match(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/ig) || []).slice(0, 3),
                };
              })()`);
              // console.log('[DIAG_BTN]', docType, diagOuter);
              // 3중 캡처(리소스 후킹 -> window.open 훅 -> 새 팝업 탭 URL)로 PDF URL 확보
              const prevTabCount = (await hero.tabs).length;
              dlUrl = await waitForCapturedPdfUrl(
                hero,
                'https://www.hi.co.kr',
                () => dlUrl,
                prevTabCount,
                4000
              );
              // [DIAG_RESULT] 제거됨
            }

            const item: TermItem = {
              insurerId: 'hyundai',
              insurerName: '현대해상',
              productName: effectiveName,
              saleStatus: statusTarget.mode,
              startDate: r.sDate,
              endDate: r.eDate,
              docType,
              title: `${effectiveName} (${r.sDate}~${r.eDate || '현재'}) ${docType}`,
              pdfUrl: dlUrl ?? '',
            };

            if (download && dlUrl) {
              const activeCookie = (await getCookies(hero).catch(async () => String((await hero.getJsValue('document.cookie').catch(() => '')) ?? ''))) || cookie;
              const res = await fetchPdf(dlUrl, activeCookie, listUrl);
              if (res.status === 401 || res.status === 403 || res.status === 429) throw new Error(`HTTP ${res.status} 차단`);
              if (res.ok && res.buf) {
                fs.writeFileSync(savePath, res.buf);
                item.localPath = savePath;
                item.bytes = res.buf.length;
                downloadedKeys.add(dlKey);
                console.log(`  [hyundai:${statusTarget.mode}] 저장: ${fname} (${res.buf.length} bytes)`);
              }
              await sleep(DELAY_MS);
            }
            partitionTermByPdfUrl(item, results, failedItems);
            if (!download || item.localPath) {
              doneKeys.add(uniqKey);
            }
          } catch (e: any) {
            if (String(e?.message).includes('차단')) throw e;
            console.warn(`  [hyundai:${statusTarget.mode}] 스킵:`, e?.message ?? e);
          }

          if (results.length % 10 === 0) {
            fs.writeFileSync(termsPath, JSON.stringify(results, null, 2), 'utf-8');
  const failedPath = path.join(path.dirname(termsPath), 'failed_terms.json');
  fs.writeFileSync(failedPath, JSON.stringify(failedItems, null, 2), 'utf-8');
  logCaptureSummary('hyundai', results.length, failedItems.length);
            fs.writeFileSync(ckptPath, JSON.stringify(Array.from(doneKeys), null, 2), 'utf-8');
          }
        }
      }

      if (limit > 0 && (results.length + failedItems.length) >= limit) break;
      const nextPage = pageNo + 1;
      const moved: boolean = await hero.getJsValue(`(() => {
        const pagingLinks = Array.from(document.querySelectorAll('.paging a, .pagination a, a[onclick*="page"], a[onclick*="Page"]'));
        const numLink = pagingLinks.find(a => (a.textContent || '').trim() === ${JSON.stringify(String(nextPage))});
        if (numLink && typeof numLink.click === 'function') {
          numLink.click();
          return true;
        }
        const nextBtn = pagingLinks.find(a => {
          const t = (a.textContent || a.getAttribute('title') || a.getAttribute('alt') || '').trim();
          return t.includes('다음') || a.classList.contains('next');
        });
        if (nextBtn && typeof nextBtn.click === 'function') {
          nextBtn.click();
          return true;
        }
        return false;
      })()`);
      if (!moved) break;
      pageNo = nextPage;
      await hero.waitForMillis(1200);
          }
        }
      }
    }
  }

  fs.writeFileSync(termsPath, JSON.stringify(results, null, 2), 'utf-8');
  fs.writeFileSync(ckptPath, JSON.stringify(Array.from(doneKeys), null, 2), 'utf-8');
}

async function main() {
  const args = process.argv.slice(2);
  const targets = (args.find((a) => a.startsWith('--target='))?.split('=')[1] ?? 'meritz,kb').split(',').map((s) => s.trim());
  const limit = Number(args.find((a) => a.startsWith('--limit='))?.split('=')[1] ?? '5');
  const saleStatusArg = (args.find((a) => a.startsWith('--sale-status='))?.split('=')[1] ?? 'all') as 'all' | 'selling' | 'discontinued';
  const docTypesArg = (args.find((a) => a.startsWith('--doc-types='))?.split('=')[1] ?? 'all') as 'all' | 'terms';
  const download = args.includes('--download');
  const hero = new Hero({ showChrome: false, sessionPersistence: false } as any);
  try {
    if (targets.includes('meritz')) await crawlMeritz(hero, limit, download).catch((e) => console.error('[meritz]', e?.message ?? e));
    if (targets.includes('kb')) await crawlKb(hero, limit, download).catch((e) => console.error('[kb]', e?.message ?? e));
    if (targets.includes('hyundai')) await crawlHyundai(hero, limit, download, saleStatusArg, docTypesArg).catch((e) => { console.error('[hyundai]', e?.stack ?? e?.message ?? e); process.exitCode = 1; });
  } finally {
    await hero.close();
  }
}
main().catch((e) => { console.error(e); process.exit(1); });
