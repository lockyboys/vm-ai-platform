/**
 * 파일명: crawler/multi/insurers.ts
 * 목적: 국내 주요 보험사별 상품공시실(약관 전용) URL과 탐색 힌트를 중앙 관리합니다.
 * 주의: 신규 보험사 추가 시 아래 INSURERS 배열에 객체 1개만 추가하면 자동으로 통합 수집에 포함됩니다.
 * /data/vm_project/crawler/multi/output/
 * 
 *└── meritz/
 *    ├── terms.json         ← 수집된 약관 목록 및 PDF URL 정보
 *    ├── checkpoint.json    ← 중단 시 이어받기 위한 진행 위치 기록
 *    └── pdfs/              ← 실제 다운로드된 약관 PDF 파일 모임 폴더!
 *        ├── 001_상품명.pdf
 *        └── 002_상품명.pdf 
 * 
 */
export interface InsurerConfig {
  id: string;
  name: string;
  disclosureUrl: string;
  tabKeywords: string[];
  rowSelectors: string[];
  nextPageSelectors: string[];
}

export const INSURERS: InsurerConfig[] = [
  {
    id: 'meritz',
    name: '메리츠화재',
    disclosureUrl: 'https://www.meritzfire.com/disclosure.do',
    tabKeywords: ['상품공시', '보험상품공시', '보험상품'],
    rowSelectors: ['table tbody tr', '.board-list li'],
    nextPageSelectors: ['a.next', 'button.next', 'a[title*="다음"]'],
  },
//   {
//     id: 'samsungfire',
//     name: '삼성화재',
//     disclosureUrl: 'https://www.samsungfire.com/vh/page/VH.HPIF0103.do',
//     tabKeywords: ['보험상품공시', '판매상품', '상품공시'],
//     rowSelectors: ['table tbody tr'],
//     nextPageSelectors: ['a.next', 'button.next', '.paging a.next'],
//   },
//   {
//     id: 'db',
//     name: 'DB손해보험',
//     disclosureUrl: 'https://www.idbins.com/FWMAIV1534.do',
//     tabKeywords: ['판매상품', '상품목록', '보험약관'],
//     rowSelectors: ['table tbody tr'],
//     nextPageSelectors: ['a.next', 'button.next'],
//   },
  {
    id: 'kb',
    name: 'KB손해보험',
    disclosureUrl: 'https://www.kbinsure.co.kr/CG802030001.ec',
    tabKeywords: ['상품목록', '약관'],
    rowSelectors: ['table tbody tr'],
    nextPageSelectors: ['a.next', 'button.next'],
  },
  // 목적: 현대해상 보험상품공시실(현행 menuId=100932) 판매 중·판매 중지 상품 약관 수집 대상 활성화
  // 주의: 구버전 menuId=101233 대신 패시브 프로브로 검증된 menuId=100932를 사용한다.
  {
    id: 'hyundai',
    name: '현대해상',
    disclosureUrl: 'https://www.hi.co.kr/serviceAction.do?menuId=100932',
    tabKeywords: ['판매 중인 상품', '판매 중지 상품', '자동차보험', '장기보험', '일반보험'],
    rowSelectors: ['table tbody tr'],
    nextPageSelectors: ['a.next', 'button.next', '.paging a'],
  },
//   {
//     id: 'samsunglife',
//     name: '삼성생명',
//     disclosureUrl: 'https://www.samsunglife.com/individual/products/disclosure/sales/PDO-PRPRI010110M',
//     tabKeywords: ['보험상품목록', '전체', '약관'],
//     rowSelectors: ['table tbody tr'],
//     nextPageSelectors: ['a.next', 'button.next'],
//   },
];