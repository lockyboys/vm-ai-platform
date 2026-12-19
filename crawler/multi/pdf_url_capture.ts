/**
 * ============================================================================
 * @file    pdf_url_capture.ts
 * @desc    다중 보험사 공시실 크롤러 공용 PDF URL 캡처 및 검증 헬퍼 모듈
 *
 * [주요 역할]
 *   1. 네트워크 리소스 후킹(getDlUrl), window.open 훅(__capturedPdfUrls),
 *      새 팝업 탭(hero.tabs) URL 추적을 하나의 폴백 체인으로 통합합니다.
 *   2. 응답 헤더 content-type이 string[] 배열로 반환되는 예외를 안전하게 정규화합니다.
 *   3. 추출된 pdfUrl이 비어 있는 레코드를 정상 목록(terms.json)에서 제외하고
 *      실패 목록(failed_terms.json)으로 분리해 데이터 정합성을 보장합니다.
 *
 * [적용 대상]
 *   - @ulixee/hero 기반 모든 보험사 크롤러 (메리츠, KB, 현대해상 등 공통)
 * ============================================================================
 */

/** 모든 보험사 공통으로 PDF 다운로드 요청을 판별하는 정규식 패턴 */
export const COMMON_PDF_URL_PATTERN =
  /\.pdf(\?|$)|FileActionServlet|fileDownload|download/i;

/**
 * 수집 실패 레코드 인터페이스 (failed_terms.json 저장용)
 */
export interface FailedTermRecord {
  /** 보험사 식별자 (예: 'meritz', 'kb', 'hyundai') */
  insurerId: string;
  /** 상품명 */
  productName: string;
  /** 문서 구분 (예: '약관', '사업방법') */
  docType?: string;
  /** 실패 사유 코드 */
  reason: 'EMPTY_PDF_URL' | 'POPUP_TIMEOUT' | 'INVALID_URL';
  /** 상세 원인 설명 */
  detail?: string;
  /** 실패 기록 시각 (ISO 8601) */
  timestamp: string;
}

/**
 * HTTP 응답 헤더의 content-type 값을 안전한 단일 문자열로 정규화합니다.
 * (일부 서버/프록시에서 string[] 배열 형태로 반환되어 정규식 타입 에러가 나는 문제를 방지)
 *
 * @param rawContentType - 응답 헤더의 원본 content-type 값
 * @returns 단일 문자열 (값이 없으면 빈 문자열)
 */
export function normalizeContentType(
  rawContentType: string | string[] | undefined
): string {
  // 배열로 들어온 경우 공백으로 합쳐 단일 문자열로 변환
  if (Array.isArray(rawContentType)) {
    return rawContentType.join(' ');
  }
  // undefined/null인 경우 빈 문자열로 안전하게 대체
  return String(rawContentType ?? '');
}

/**
 * 상대 경로 또는 공백이 섞인 URL 문자열을 안전하게 절대 URL로 변환합니다.
 * 잘못된 URL 형식이 들어와도 크롤러 전체가 중단되지 않고 null을 반환합니다.
 *
 * @param rawUrl  - DOM 속성, 네트워크 응답, 팝업 등에서 추출한 원본 URL
 * @param baseUrl - 상대 경로를 해석할 기준 도메인 (예: 'https://www.hi.co.kr')
 * @returns 정규화된 절대 URL 문자열 (파싱 실패 시 null)
 */
export function safeResolveUrl(
  rawUrl: string | null | undefined,
  baseUrl: string
): string | null {
  const trimmed = String(rawUrl ?? '').trim();
  // 빈 문자열, javascript 스킴, about:blank는 유효한 다운로드 URL이 아니므로 제외
  if (!trimmed || /^javascript:/i.test(trimmed) || trimmed === 'about:blank') {
    return null;
  }
  try {
    return new URL(trimmed, baseUrl).href;
  } catch {
    // 비정상 URL 형식이더라도 전체 배치가 멈추지 않도록 null 반환
    return null;
  }
}

/**
 * 버튼 클릭 이후 PDF URL을 3가지 경로로 동시에 추적해 반환합니다.
 *
 * [추적 우선순위]
 *   1순위: 현재 탭 네트워크 리소스 후킹 (getDlUrl)
 *   2순위: 페이지 내 window.open 훅으로 기록된 window.__capturedPdfUrls
 *   3순위: 클릭으로 새로 열린 팝업 탭(hero.tabs)의 최종 URL
 *
 * @param hero         - @ulixee/hero 인스턴스
 * @param baseUrl      - 상대 경로를 절대 URL로 변환할 기준 도메인
 * @param getDlUrl     - 네트워크 리소스 리스너가 갱신하는 dlUrl getter 함수
 * @param prevTabCount - 버튼 클릭 직전의 hero.tabs 개수
 * @param maxWaitMs    - 최대 대기 시간 (밀리초, 기본값 4000ms)
 * @returns 확보된 절대 PDF URL 문자열 (시간 초과 시 null)
 */
export async function waitForCapturedPdfUrl(
  hero: any,
  baseUrl: string,
  getDlUrl: () => string | null,
  prevTabCount: number,
  maxWaitMs = 4000
): Promise<string | null> {
  // 250ms 간격으로 폴링하여 불필요한 대기를 줄이고 빠르게 반환
  const intervalMs = 250;
  const maxLoops = Math.ceil(maxWaitMs / intervalMs);

  for (let loop = 0; loop < maxLoops; loop++) {
    // 1순위: 현재 탭에서 가로챈 네트워크 리소스 URL 확인
    const hookedUrl = safeResolveUrl(getDlUrl(), baseUrl);
    if (hookedUrl) {
      return hookedUrl;
    }

    // 2순위: 브라우저 window.open 훅이 캡처한 URL 배열 스캔
    const capturedList = (await hero.getJsValue(
      `(() => (window.__capturedPdfUrls || []).slice())()`
    )) as string[];
    const matchedHook = Array.isArray(capturedList)
      ? capturedList.find((u) => COMMON_PDF_URL_PATTERN.test(u))
      : undefined;
    if (matchedHook) {
      const resolvedHook = safeResolveUrl(matchedHook, baseUrl);
      if (resolvedHook) return resolvedHook;
    }

    // 3순위: 클릭으로 새 탭(팝업)이 열린 경우 URL 검사 후 탭 정리
    const currentTabs = await hero.tabs;
    if (currentTabs.length > prevTabCount) {
      const popupTab = currentTabs[currentTabs.length - 1];
      const popupUrl: string = await popupTab.url;
      // 빈 탭(about:blank)이 아닌 실제 PDF/서블릿 URL인 경우에만 채택
      if (
        popupUrl &&
        popupUrl !== 'about:blank' &&
        COMMON_PDF_URL_PATTERN.test(popupUrl)
      ) {
        // 메모리 누수 방지를 위해 팝업 탭은 URL 확보 즉시 닫기
        await popupTab.close().catch(() => {});
        const resolvedPopup = safeResolveUrl(popupUrl, baseUrl);
        if (resolvedPopup) return resolvedPopup;
      }
    }

    // 다음 폴링 주기까지 대기
    await hero.waitForMillis(intervalMs);
  }

  return null;
}

/**
 * 수집된 약관 항목의 pdfUrl 유효성을 검사해 정상 목록과 실패 목록으로 분리합니다.
 * 빈 pdfUrl이 terms.json에 적재되어 RAG 동기화 품질을 떨어뜨리는 것을 방지합니다.
 *
 * @param item        - 검사할 약관 항목 (pdfUrl 필드 포함)
 * @param validList   - 정상 항목을 추가할 배열 (terms.json 저장 대상)
 * @param failedList  - 실패 항목을 추가할 배열 (failed_terms.json 저장 대상)
 * @returns 정상 목록에 추가되었으면 true, 실패 목록으로 분리되었으면 false
 */
export function partitionTermByPdfUrl<
  T extends { insurerId: string; productName: string; docType?: string; pdfUrl: string }
>(
  item: T,
  validList: T[],
  failedList: FailedTermRecord[]
): boolean {
  const cleanUrl = (item.pdfUrl ?? '').trim();

  // URL이 비어 있거나 공백뿐이면 실패 목록으로 격리
  if (!cleanUrl) {
    failedList.push({
      insurerId: item.insurerId,
      productName: item.productName,
      docType: item.docType,
      reason: 'EMPTY_PDF_URL',
      detail: '클릭 및 대기 시간 내 PDF URL 미확보',
      timestamp: new Date().toISOString(),
    });
    return false;
  }

  // 유효한 URL은 앞뒤 공백을 정리한 뒤 정상 목록에 적재
  validList.push({ ...item, pdfUrl: cleanUrl });
  return true;
}

/**
 * 수집 완료 후 정상 적재 건수와 실패 분리 건수를 콘솔에 요약 출력합니다.
 *
 * @param insurerId   - 보험사 식별자 (예: 'hyundai', 'meritz', 'kb')
 * @param validCount  - terms.json에 저장된 정상(pdfUrl 확보) 건수
 * @param failedCount - failed_terms.json으로 격리된 실패(pdfUrl 누락) 건수
 */
export function logCaptureSummary(
  insurerId: string,
  validCount: number,
  failedCount: number
): void {
  const total = validCount + failedCount;
  const successRate = total > 0 ? ((validCount / total) * 100).toFixed(1) : '0.0';
  console.log(
    `[${insurerId}] PDF URL 수집 요약: 전체=${total}건 | 정상=${validCount}건 | 실패격리=${failedCount}건 | 성공률=${successRate}%`
  );
}
