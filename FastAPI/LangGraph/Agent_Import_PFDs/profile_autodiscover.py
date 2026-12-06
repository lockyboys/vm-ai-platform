"""공개 공시실 수집 프로파일 자동 탐색·생성·검증기 (사이트 비종속).

목적 (2026-10-25 LuckyBoys 지시: "프로그램에 맡겨 스스로 고치게")
    사람이나 에이전트가 사이트 구조를 대신 조사하지 않아도, 프로그램이 스스로
    1) 브라우저(Playwright)로 시작 페이지를 열고 목록을 차례로 클릭하며 XHR 요청·응답을 기록하고
    2) 기록만 보고 수집 프로파일(steps/seeds/document)을 추론하고
    3) 실제로 끝까지 한 경로를 따라가 PDF 1건을 받아 검증한 뒤
    4) 검증에 실패하면 다른 항목을 골라 다시 탐색한다(최대 시도 횟수 config).
    이 파일에는 특정 사이트 이름·URL·필드명이 없다. 사이트 정보는 입력과 캡처 데이터뿐이다.

입력 (stdin JSON)
    {"mode": "auto"|"discover"|"validate",
     "name": "<프로파일 이름 [a-z0-9_]>",
     "start_urls": [{"url": "https://...", "vars": {"sale_label": "판매중"}}, ...],   # discover/auto
     "document_keyword": "약관",                                                     # 받을 문서 종류
     "apply": false}                                                                 # true일 때만 프로파일 저장
    - discover: 탐색·추론만(저장 없음, 후보 프로파일 출력)
    - validate: 저장된 프로파일을 실제 1경로로 검증(PDF 1건 임시 다운로드 후 삭제)
    - auto    : 저장된 프로파일이 검증되면 그대로 사용. 없거나 실패하면 재탐색→검증→(apply면) 저장
출력: stdout JSON 보고서. 캡처·후보·검증 증빙은 config.OUTPUT_PATH 아래 autodiscover 폴더에 남긴다.
안전: GET/POST 조회와 공개 PDF 다운로드만 한다. 로그인·입력폼 제출·외부 호스트 접근 없음.
"""
from __future__ import annotations

import importlib.util
import json
import re
import shutil
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402 - 루트 공통 설정(사용자 지침 4)
from common.common_function import now_kst_iso, write_json_atomic  # noqa: E402

_SETTINGS = config.PROFILE_AUTODISCOVER
NAME_PATTERN = re.compile(r"^[a-z0-9_]{1,64}$")
DOC_VAR = "doc_file"          # 프로파일에서 문서 파일명을 담는 변수 이름
ENGINE_PATH = Path(__file__).resolve().with_name("public_document_catalog_collector.py")


# ---------------------------------------------------------------------------
# 순수 추론 함수 (네트워크·브라우저 없이 테스트)
# ---------------------------------------------------------------------------
def find_lists(data: Any, prefix: str = "") -> list[tuple[str, list]]:
    """응답 JSON에서 '객체들의 목록'을 키 순서대로 찾는다(중첩은 점 경로). 빈 목록·값 목록은 제외."""
    found: list[tuple[str, list]] = []
    if not isinstance(data, dict):
        return found
    for key, value in data.items():
        path = f"{prefix}{key}"
        if isinstance(value, list) and value and all(isinstance(item, dict) for item in value):
            found.append((path, value))
        elif isinstance(value, dict):
            found.extend(find_lists(value, path + "."))
    return found


def _text(value: Any) -> str:
    """비교용 문자열(공백 정리). None은 빈 문자열."""
    return re.sub(r"\s+", " ", "" if value is None else str(value)).strip()


def score_element(item: dict, element: dict) -> int:
    """화면 요소가 목록 항목을 그린 것인지 점수화한다(속성값·전체 텍스트의 '완전 일치'만 센다).

    element = {"text": 보이는 글자, "attrs": {속성명: 값}}. 부분 문자열 일치는 오클릭 위험이 커서 제외.
    """
    values = {_text(v) for v in item.values() if _text(v)}
    score = sum(1 for name, value in element.get("attrs", {}).items()
                if name not in {"class", "style", "id", "href", "type", "title"} and _text(value) in values)
    if _text(element.get("text")) in values:
        score += 1
    return score


def _file_value(response: Any, keyword: str) -> tuple[str, str, str] | None:
    """파일 키 필드(config document_file_key_keywords, 대소문자 무시) 값에 keyword 가 있으면 (경로, 필드, 값) (2026-11-21 "③").

    값에 '.pdf' 가 없어도 파일명·파일경로 키로 문서를 알아보기 위함(메리츠 11/21 'ortxtFileNm·atcFilePthNm').
    """
    words = [str(w).lower() for w in _SETTINGS.get("document_file_key_keywords", [])]
    for path, items in find_lists(response):
        for item in items:
            for field, value in item.items():
                if any(w in str(field).lower() for w in words) and keyword in _text(value):
                    return path, field, str(value).strip()
    return None


def list_sample_text(path: Any, item: Any) -> str:
    """목록 첫 항목의 값 2개를 '경로:값1|값2'(80자)로 (2026-11-21 "④"). 빈 값은 건너뛴다.

    잘못된 입력(경로 빈 값·문자열 아님, 항목 dict 아님) → ValueError.
    """
    if not isinstance(path, str) or not path:
        raise ValueError("path must be non-empty text")
    if not isinstance(item, dict):
        raise ValueError("item must be a dict")
    values = [_text(v) for v in item.values() if isinstance(v, (str, int, float)) and _text(v)][:2]
    return f"{path}:{'|'.join(values)}"[:80]


def pick_document_value(response: Any, keyword: str) -> tuple[str, str, str] | None:
    """응답 목록에서 keyword가 들어간 .pdf 파일명을 찾는다 → (목록 경로, 필드명, 값). 없으면 None."""
    for path, items in find_lists(response):
        for item in items:
            for field, value in item.items():
                text = _text(value)
                if text.lower().endswith(".pdf") and keyword in text:
                    return path, field, str(value).strip()   # 원문 보존(파일명 안 연속 공백 유지)
    # 2026-11-21 "③": '.pdf' 값이 없으면 파일 키 필드 값에서 찾는다
    return _file_value(response, keyword)


def pdf_fields(response: Any) -> list[tuple[str, str, str]]:
    """응답 목록에서 값이 '.pdf' 로 끝나는 (목록 경로, 필드, 값) 을 모두 모은다 (2026-11-22 "⑧").

    파일명에 문서 키워드가 없는 사이트(메리츠 11/22 salPdList file1~file3 = '/cu/car/…U.pdf')용 후보.
    응답이 dict 가 아니면 빈 목록. 빈 값·중복은 뺀다.
    """
    found: list[tuple[str, str, str]] = []
    for path, items in find_lists(response):
        for item in items:
            for field, value in item.items():
                text = _text(value)
                if text.lower().endswith(".pdf") and (path, field, text) not in found:
                    found.append((path, field, text))
    return found


def pdf_fields_with_twins(response: Any) -> list[tuple]:
    """pdf_fields 결과에 '쌍둥이 값'을 붙인다 → (목록 경로, 필드, 값, [쌍둥이 값...]) (2026-11-22 17:25).

    쌍둥이 = 같은 항목에서 키 이름이 그 필드로 시작하는 다른 키의 값(예: file1 과 암호화본 'file1#[E]').
    다운로드 요청에는 원래 경로 대신 암호화본이 실릴 수 있어(17:25 버튼 클릭 뒤 일치 0건) 비교 후보에 넣는다.
    응답이 dict 가 아니면 빈 목록.
    """
    found: list[tuple] = []
    for path, items in find_lists(response):
        for item in items:
            for field, value in item.items():
                text = _text(value)
                if not text.lower().endswith(".pdf"):
                    continue
                twins = [_text(v) for k, v in item.items() if k != field and str(k).startswith(str(field)) and _text(v)]
                if all(entry[:3] != (path, field, text) for entry in found):
                    found.append((path, field, text, twins))
    return found


def keyword_buttons(elements: Any, keyword: Any, max_chars: Any) -> list[dict]:
    """화면 요소 중 글자에 keyword 가 들고 길이가 max_chars 이하인 것(보이는 것 먼저) (2026-11-22 "⑧").

    긴 글자('이용약관 및 개인정보…')는 하단 메뉴라 뺀다. 잘못된 입력 → ValueError.
    """
    if not isinstance(elements, list):
        raise ValueError("elements must be a list")
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("max_chars must be a positive int")
    picked = [e for e in elements if isinstance(e, dict)
              and keyword in _text(e.get("text")) and len(_text(e.get("text"))) <= max_chars]
    return sorted(picked, key=lambda e: 1 if e.get("hidden") else 0)


def match_pdf_request(requests: Any, candidates: Any) -> tuple[str, str, str] | None:
    """버튼 클릭 뒤 요청(주소·본문)에 후보 .pdf 값(원문·인코딩·파일 이름)이 든 첫 후보 (2026-11-22 "⑧").

    잘못된 입력(목록 아님, 요청 url 문자열 아님) → ValueError. 없으면 None.
    """
    if not isinstance(requests, list) or not isinstance(candidates, list):
        raise ValueError("requests and candidates must be lists")
    for request in requests:
        if not isinstance(request, dict) or not isinstance(request.get("url"), str):
            raise ValueError("each request must have a url text")
        seen = urllib.parse.unquote(request["url"] + " " + str(request.get("post_data") or ""))
        for candidate in candidates:
            value = candidate[2]
            # 2026-11-22: 4번째 칸이 있으면 쌍둥이 값(암호화본 등)도 비교, 돌려줄 때는 (경로, 필드, 값) 3칸
            twins = list(candidate[3]) if len(candidate) > 3 else []
            if value in seen or value.rsplit("/", 1)[-1] in seen or any(t and t in seen for t in twins):
                return tuple(candidate[:3])
    return None


# 2026-11-22 "⑩": 문서 버튼 후보 수집 JS. 화면에 보이는 a/button/[onclick] 마다 data-sps-doc 번호를 붙이고
# 글자, 라벨(title·aria-label·안쪽 img alt), 버튼이 든 표 칸의 머리글(thead 마지막 줄 th, 없으면 첫 줄 th)을 돌려준다.
# (첨부 self_healer 의 '머리글에 약관 + 다운/보기 버튼' 방식을 사이트 이름 없이 일반화)
_DOC_BUTTONS_JS = """
(limit) => {
  const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const out = [];
  for (const el of Array.from(document.querySelectorAll('a,button,[onclick],[ng-click],[data-ng-click]'))) {
    if (out.length >= limit) break;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (el.closest('header,nav,footer,#header,#footer,#gnb')) continue;
    const img = el.querySelector('img');
    // 2026-11-22 "⑩-2": 보이는 글자가 없으면 숨김 글자(접근성용 span)를 라벨로
    const label = clean([el.getAttribute('title'), el.getAttribute('aria-label'), el.getAttribute('alt'), img && img.getAttribute('alt'), clean(el.innerText) ? '' : el.textContent].filter(Boolean).join(' '));
    let header = '';
    const td = el.closest('td');
    const tr = td && td.closest('tr');
    const tbl = tr && tr.closest('table');
    if (td && tr && tbl) {
      const ci = Array.from(tr.children).indexOf(td);
      let ths = tbl.querySelectorAll('thead tr:last-child th');
      if (!ths.length) { const first = tbl.querySelector('tr'); ths = first ? first.querySelectorAll('th') : []; }
      if (ci >= 0 && ths[ci]) header = clean(ths[ci].innerText);
    }
    el.setAttribute('data-sps-doc', String(out.length));
    out.push({doc: out.length, text: clean(el.innerText).slice(0, 60), label: label.slice(0, 60), header: header.slice(0, 40)});
  }
  return out;
}
"""


# 2026-11-22 "⑩-보강": 키워드가 자기 글자나 속성에 든 화면 요소 10개(증빙용). 버튼이 어떤 모양인지 확인한다.
_KEYWORD_NODES_JS = """
(kw) => {
  const out = [];
  for (const el of Array.from(document.body.querySelectorAll('*'))) {
    if (out.length >= 10) break;
    if (el.closest('header,nav,footer,#header,#footer,#gnb')) continue;
    const own = Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.textContent).join(' ');
    const attrs = Array.from(el.attributes).map(a => a.value).join(' ');
    if (!(own.includes(kw) || attrs.includes(kw))) continue;
    const r = el.getBoundingClientRect();
    const parent = el.parentElement ? el.parentElement.outerHTML.replace(/\\s+/g, ' ').slice(0, 160) : '';
    out.push({tag: el.tagName.toLowerCase(), shown: r.width > 0 && r.height > 0,
              html: el.outerHTML.replace(/\\s+/g, ' ').slice(0, 160), parent});
  }
  return out;
}
"""


def doc_buttons(records: Any, keyword: Any, max_chars: Any, label_max_chars: Any = None) -> list[dict]:
    """_DOC_BUTTONS_JS 결과에서 문서 버튼 후보를 고른다 (2026-11-22 "⑩").

    순서: ① 글자에 키워드(짧은 글자) ② 라벨(title·alt)에 키워드(짧은 라벨) ③ 표 머리글에 키워드 + 버튼 글자가 짧음.
    긴 글자('이용약관 및 개인정보…')는 하단 메뉴라 뺀다. 돌려주는 항목에는 클릭용 selector 가 붙는다.
    잘못된 입력(목록 아님, 키워드 빈 값, 글자 수 양의 정수 아님, doc 정수 아님) → ValueError.
    """
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars <= 0:
        raise ValueError("max_chars must be a positive int")
    # 2026-11-22 "⑩-2": 라벨(title·alt·숨김 글자) 상한. 생략하면 max_chars 와 같다.
    label_limit = max_chars if label_max_chars is None else label_max_chars
    if isinstance(label_limit, bool) or not isinstance(label_limit, int) or label_limit <= 0:
        raise ValueError("label_max_chars must be a positive int")
    ranked: list[tuple[int, int, dict]] = []
    for record in records:
        if not isinstance(record, dict) or isinstance(record.get("doc"), bool) or not isinstance(record.get("doc"), int):
            raise ValueError("each record needs an int doc")
        text, label, header = _text(record.get("text")), _text(record.get("label")), _text(record.get("header"))
        if keyword in text and len(text) <= max_chars:
            rank = 0
        elif keyword in label and len(label) <= label_limit:
            rank = 1
        # 2026-11-22 "⑩-3": 머리글이 키워드면 버튼 글자(숨김 안내문 포함)는 라벨 상한까지 허용
        elif keyword in header and len(text) <= label_limit:
            rank = 2
        else:
            continue
        ranked.append((rank, record["doc"], {**record, "selector": f'[data-sps-doc="{record["doc"]}"]'}))
    return [item for _rank, _doc, item in sorted(ranked, key=lambda x: (x[0], x[1]))]


def probe_summary(probe: Any) -> str:
    """버튼 탐색 기록 중 마지막 것을 짧은 증빙으로 (2026-11-22 "⑨").

    probe: [{"cands": int, "buttons": [글자...], "clicks": [...], "matched": bool}, ...]
    → 'pdf_probe=cands:84,buttons:2,matched:0; ' (기록이 없으면 'pdf_probe=none; ').
    잘못된 입력(목록 아님, 항목 dict 아님, cands 정수 아님, buttons 목록 아님) → ValueError.
    """
    if not isinstance(probe, list):
        raise ValueError("probe must be a list")
    for entry in probe:
        if not isinstance(entry, dict) or isinstance(entry.get("cands"), bool) \
                or not isinstance(entry.get("cands"), int) or not isinstance(entry.get("buttons"), list):
            raise ValueError("each probe entry needs int cands and list buttons")
    if not probe:
        return "pdf_probe=none; "
    last = probe[-1]
    return f"pdf_probe=cands:{last['cands']},buttons:{len(last['buttons'])},matched:{1 if last.get('matched') else 0}; "


def _var_name(field: str) -> str:
    """응답 필드명을 프로파일 변수 이름으로 바꾼다(GOODS_TYPE → goods_type, goodsIdx → goodsidx)."""
    return re.sub(r"[^a-z0-9_]", "_", field.lower())


def _find_link(calls: list[dict], i: int, value: str) -> tuple[int, str, str] | None:
    """i번째 요청값이 앞선 응답(가까운 단계부터) 목록 항목의 어느 필드에서 왔는지 찾는다."""
    for j in range(i - 1, -1, -1):
        for path, items in find_lists(calls[j]["response"]):
            for item in items:
                for field, field_value in item.items():
                    if _text(field_value) == value:
                        return j, path, field
    return None


def parse_form_body(text: str | None) -> tuple[dict, str]:
    """폼 본문을 해석하고 문자셋을 판별한다(UTF-8 우선, 실패 시 cp949). → (값 dict, 문자셋).

    국내 ASP 문서 서버는 파일명을 cp949로 퍼센트 인코딩해 보낸다(2026-10-25 실제 캡처로 확인).
    """
    if not text:
        return {}, "utf-8"
    for charset in ("utf-8", "cp949"):
        try:
            parsed = urllib.parse.parse_qs(text, keep_blank_values=True, encoding=charset, errors="strict")
        except UnicodeDecodeError:
            continue
        return {key: values[-1] for key, values in parsed.items()}, charset
    return {}, "utf-8"


def volatile_params(calls: list[dict]) -> set[str]:
    """요청마다 값이 모두 다르고 어떤 앞선 응답에서도 오지 않는 파라미터(캐시 방지 난수 등)를 찾는다.

    이런 값은 서버가 의미 없이 받는 값이라 프로파일에서 뺀다(넣으면 연결 추론이 실패한다).
    """
    if len(calls) < 2:
        return set()
    common = set.intersection(*(set(call["body"]) for call in calls))
    found = set()
    for param in common:
        values = [_text(call["body"][param]) for call in calls]
        if len(set(values)) == len(values) and all(
                _find_link(calls, i, values[i]) is None for i in range(1, len(calls))):
            found.add(param)
    return found


def infer_document(download: dict, file_name: str, var: str, base_host: str | None = None) -> dict:
    """캡처된 다운로드 요청에서 파일명 자리를 변수로 바꿔 document 설정을 만든다.

    문서 서버가 목록 사이트와 다른 호스트면 절대 URL로 남긴다(엔진이 allowed_hosts로 재검사).
    """
    parts = urllib.parse.urlsplit(str(download.get("url", "")))
    origin = "" if base_host in (None, parts.hostname) else f"{parts.scheme}://{parts.netloc}"
    path_query = origin + parts.path + (f"?{parts.query}" if parts.query else "")
    document: dict[str, Any] = {"file_var": var}
    replaced = False
    for encoded in (urllib.parse.quote(file_name, safe=""), urllib.parse.quote(file_name, safe="/"),
                    urllib.parse.quote_plus(file_name)):
        if encoded in parts.query:
            path_query = origin + parts.path + "?" + parts.query.replace(encoded, "{" + var + "|q}")
            replaced = True
            break
    body = {key: ("{" + var + "}" if _text(value) == _text(file_name) else value)
            for key, value in (download.get("body") or {}).items()}
    if any(value == "{" + var + "}" for value in body.values()):
        replaced = True
    if not replaced:
        raise ValueError("download request does not contain the file name")
    document["url_template"] = path_query
    if str(download.get("method", "GET")).upper() == "POST":
        document["method"] = "POST"
        document["body"] = body
    if download.get("charset", "utf-8") != "utf-8":
        document["body_charset"] = download["charset"]
    return document


def infer_profile(name: str, base_url: str, runs: list[dict], keyword: str | None = None) -> dict:
    """시작 페이지별 캡처(runs)에서 수집 프로파일을 추론한다.

    규칙(사이트 비종속):
    - 첫 요청 본문: 시작 페이지마다 값이 다르면 시드 변수({파라미터명}), 같으면 고정값.
    - 이후 요청: 직전 요청과 값이 '바뀐' 파라미터는 앞선 응답 목록 항목의 필드에서 온 값으로 보고
      그 필드를 export 변수로 연결한다. 바뀌지 않은 파라미터는 직전 단계 템플릿을 그대로 잇는다.
    - 마지막 응답에서 다운로드한 파일명이 있는 필드를 문서 변수로 쓴다.
    추론할 수 없으면 ValueError(추측으로 잘못된 프로파일을 만들지 않음).
    """
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise ValueError("profile name must match [a-z0-9_]{1,64}")
    if not runs:
        raise ValueError("at least one captured run is required")
    if any(not run["calls"] for run in runs):
        raise ValueError("captured run has no list requests")
    if len({run["calls"][0]["path"] for run in runs}) != 1:
        raise ValueError("every start page must share the same first request")
    # 화면마다 중간 단계를 건너뛸 수 있다(예: 판매중지 화면). 가장 긴 경로를 구조로 쓰고,
    # 같은 경로를 탄 시작 페이지끼리만 연결 규칙을 교차 확인한다. 나머지는 시드 값만 제공.
    structural = max(runs, key=lambda run: len(run["calls"]))
    structure = [c["path"] for c in structural["calls"]]
    linked_runs = [run for run in runs if [c["path"] for c in run["calls"]] == structure]
    count = len(structure)
    skip = volatile_params(structural["calls"])

    steps = [{"url": call["path"], "body": {}, "list_path": None, "export": {}} for call in structural["calls"]]
    seed_vars: list[dict] = [dict(run["start"].get("vars", {})) for run in runs]

    # 1) 첫 요청: 시작 페이지 간 차이 → 시드 변수
    for param in runs[0]["calls"][0]["body"]:
        if param in skip:
            continue
        values = [_text(run["calls"][0]["body"].get(param)) for run in runs]
        if len(set(values)) > 1:
            steps[0]["body"][param] = "{" + param + "}"
            for index, value in enumerate(values):
                seed_vars[index][param] = value
        else:
            steps[0]["body"][param] = runs[0]["calls"][0]["body"][param]

    # 2) 이후 요청: 바뀐 값은 앞선 응답 필드로 연결, 안 바뀐 값은 이전 템플릿 승계
    for i in range(1, count):
        previous_template = steps[i - 1]["body"]
        for param in structural["calls"][i]["body"]:
            if param in skip:
                continue
            template = None
            for run in linked_runs:
                calls = run["calls"]
                value = _text(calls[i]["body"].get(param))
                before = calls[i - 1]["body"].get(param)
                if before is not None and _text(before) == value and param in previous_template:
                    candidate = previous_template[param]
                elif not value:
                    candidate = ""
                else:
                    link = _find_link(calls, i, value)
                    if link is None:
                        raise ValueError(f"cannot link request value: step {i} {param}={value!r}")
                    j, path, field = link
                    if steps[j]["list_path"] not in (None, path):
                        raise ValueError(f"conflicting list paths at step {j}: {steps[j]['list_path']} vs {path}")
                    steps[j]["list_path"] = path
                    steps[j]["export"][_var_name(field)] = field
                    candidate = "{" + _var_name(field) + "}"
                if template is not None and template != candidate:
                    raise ValueError(f"start pages disagree on step {i} {param}: {template!r} vs {candidate!r}")
                template = candidate
            steps[i]["body"][param] = template

    # 3) 마지막 응답에서 문서 파일명 필드
    last = steps[-1]
    for run in linked_runs:
        located = None
        for path, items in find_lists(run["calls"][-1]["response"]):
            for item in items:
                for field, value in item.items():
                    if _text(value) == _text(run["file_name"]):
                        located = (path, field)
                        break
                if located:
                    break
            if located:
                break
        if located is None:
            raise ValueError(f"downloaded file name not found in last response: {run['file_name']!r}")
        if last["list_path"] not in (None, located[0]) or last["export"].get(DOC_VAR) not in (None, located[1]):
            raise ValueError("start pages disagree on the document field")
        last["list_path"] = located[0]
        last["export"][DOC_VAR] = located[1]
    for index, step in enumerate(steps):
        if not step["list_path"]:
            raise ValueError(f"cannot link step {index}: no later request uses its list")

    base = urllib.parse.urlsplit(base_url)
    document = infer_document(structural["download"], structural["file_name"], DOC_VAR, base.hostname)
    hosts = [base.hostname]
    document_host = urllib.parse.urlsplit(str(structural["download"].get("url", ""))).hostname
    if document_host and document_host not in hosts:
        hosts.append(document_host)
    start_vars = runs[0]["start"].get("vars", {})
    if start_vars:
        document["subdir_var"] = "sale_label" if "sale_label" in start_vars else next(iter(start_vars))
    first_type = str(runs[0]["calls"][0].get("content_type", "")).lower()
    pages = []
    for run, variables in zip(runs, seed_vars):
        start = urllib.parse.urlsplit(run["start"]["url"])
        pages.append({"url": (start.path or "/") + (f"?{start.query}" if start.query else ""), "vars": variables})
    return {
        "_comment": f"profile_autodiscover가 {now_kst_iso()}에 브라우저 캡처로 자동 생성(키워드: {keyword or '-'}).",
        "name": name,
        "base_url": f"{base.scheme}://{base.netloc}",
        "allowed_hosts": hosts,
        "request": {"method": "POST", "body_format": "json" if "json" in first_type else "form",
                    "headers": {"User-Agent": _SETTINGS["user_agent"], "X-Requested-With": "XMLHttpRequest",
                                "Referer": runs[0]["start"]["url"]},
                    "delay_seconds": _SETTINGS["delay_seconds"], "timeout_seconds": _SETTINGS["timeout_seconds"]},
        "seeds": {"pages": pages},
        "steps": steps,
        "document": document,
        "time_limit_seconds": int(config.PUBLIC_DOCUMENT_COLLECTOR["max_time_limit_seconds"]),
    }


# ---------------------------------------------------------------------------
# 브라우저 캡처 (Playwright, 서버에서 실행)
# ---------------------------------------------------------------------------
_COLLECT_JS = """
(limit) => {
  const nodes = Array.from(document.querySelectorAll('a,button,[onclick],[data-idx],li,td'));
  const out = [];
  for (const el of nodes) {
    if (out.length >= limit) break;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (el.closest('header,nav,footer,#header,#footer,#gnb')) continue;
    const attrs = {};
    for (const a of el.attributes) attrs[a.name.toLowerCase()] = a.value;
    el.setAttribute('data-sps-pick', String(out.length));
    // 2026-11-19 "②": 화면에 안 보이는 요소 표시(클릭 후보 뒤로 미룸)
    const cs = window.getComputedStyle(el);
    const hidden = cs.visibility === 'hidden' || cs.display === 'none' || Number(cs.opacity) === 0
                   || r.bottom < 0 || r.right < 0;
    out.push({index: out.length, text: (el.innerText || '').trim().slice(0, 200), attrs, hidden});
  }
  return out;
}
"""


def _parse_body(post_data: str | None, content_type: str) -> dict:
    """요청 본문을 dict로 바꾼다. JSON/폼 이외(암호화 등)는 빈 dict → 추론 단계에서 연결 실패로 드러남."""
    if not post_data:
        return {}
    if "json" in content_type.lower():
        try:
            data = json.loads(post_data)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return parse_form_body(post_data)[0]


# 화면의 링크(a[href])를 모으고, 클릭할 수 있게 순번 표시(data-sps-start)를 단다. 상한은 config.
_LINKS_JS = """(limit) => Array.from(document.querySelectorAll('a[href]')).slice(0, limit).map((a, i) => {
    a.setAttribute('data-sps-start', String(i));
    return {index: i, href: a.href, text: (a.innerText || a.textContent || a.title || '').trim().slice(0, 100)};
})"""


def site_home(url: Any) -> str:
    """현재 주소의 사이트 첫 화면 'scheme://호스트(:포트)/' 를 돌려준다(경로·질의·# 제거).

    고를 메뉴가 없을 때 첫 화면 메뉴에서 다시 찾기 위해 쓴다. 잘못된 입력(절대 http(s) 주소 아님) → ValueError.
    """
    if not isinstance(url, str) or not url:
        raise ValueError("url must be non-empty text")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError(f"url must be absolute http(s): {url!r}")
    return f"{parts.scheme}://{parts.netloc}/"


def call_key(call: Any) -> str:
    """응답 1건을 구분하는 키 = 주소 + 요청 본문(키 정렬 JSON). 본문이 없거나 비면 주소만 (2026-11-16).

    왜: 한 주소로 모든 데이터를 주는 사이트(RPC 형태)는 분류·상품·문서 목록이 주소로 구분되지 않는다.
    잘못된 입력(dict 아님, path 가 비었거나 문자열 아님) → ValueError.
    """
    if not isinstance(call, dict) or not isinstance(call.get("path"), str) or not call["path"]:
        raise ValueError("call must be a dict with a non-empty path")
    body = call.get("body")
    if not body:
        return call["path"]
    return call["path"] + "?" + json.dumps(body, ensure_ascii=False, sort_keys=True, default=str)


def _key_or_path(item: Any) -> str:
    """content_calls 용: call_key 를 쓰되, 모양이 이상한 항목은 예전처럼 path 문자열로 본다."""
    try:
        return call_key(item)
    except ValueError:
        return str(item.get("path")) if isinstance(item, dict) else ""


def content_calls(calls: Any, page_marks: Any) -> list[dict]:
    """페이지마다 받은 응답 중 '2개 이상 페이지에서 반복된 경로'(메뉴·공통 데이터)를 뺀 응답만 돌려준다.

    page_marks: 각 페이지를 열기 시작한 시점의 len(calls) 목록(0 이상, 줄어들지 않음, len(calls) 이하).
    페이지가 하나면 아무것도 빼지 않는다(기존 사이트 동작 유지). 잘못된 입력 → ValueError.
    """
    if not isinstance(calls, list):
        raise ValueError("calls must be a list")
    if not isinstance(page_marks, list) or not page_marks:
        raise ValueError("page_marks must be a non-empty list")
    previous = 0
    for mark in page_marks:
        if isinstance(mark, bool) or not isinstance(mark, int) or mark < previous or mark > len(calls):
            raise ValueError("page_marks must be non-decreasing ints within calls")
        previous = mark
    pages_of: dict[str, set[int]] = {}
    bounds = list(page_marks) + [len(calls)]
    for page_no in range(len(page_marks)):
        for item in calls[bounds[page_no]:bounds[page_no + 1]]:
            pages_of.setdefault(_key_or_path(item), set()).add(page_no)   # 2026-11-16: 주소+요청 본문
    return [item for item in calls if len(pages_of.get(_key_or_path(item), set())) < 2]


def has_document_signal(calls: Any, keyword: Any) -> bool:
    """받은 응답에 문서 파일(.pdf) 흔적이 있는지 본다(메뉴를 따라가다 '문서 목록 도착'을 판정).

    문서 키워드('약관') 글자만으로는 신호로 보지 않는다(메뉴·하단에 '이용약관' 같은 글자가 흔해 오판).
    잘못된 입력(calls 목록 아님, keyword 빈 값) → ValueError.
    """
    if not isinstance(calls, list):
        raise ValueError("calls must be a list")
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if any(".pdf" in json.dumps(item.get("response"), ensure_ascii=False).lower()
           for item in calls if isinstance(item, dict)):
        return True
    # 2026-11-21 "③": 값에 .pdf 가 없어도 파일 키 필드 값에 문서 키워드가 있으면 신호
    return any(_file_value(item.get("response"), keyword) for item in calls if isinstance(item, dict))


def pick_list_call(calls: Any, keyword: Any) -> dict:
    """목록 내려가기를 시작할 응답: 문서 신호가 있는 마지막 응답, 없으면 예전처럼 마지막 응답.

    잘못된 입력 → ValueError, 응답이 하나도 없으면 ValueError.
    """
    if not isinstance(calls, list) or not isinstance(keyword, str) or not keyword:
        raise ValueError("calls must be a list and keyword non-empty text")
    if not calls:
        raise ValueError("no JSON calls to start from")
    with_signal = [item for item in calls if has_document_signal([item], keyword)]
    if with_signal:
        return with_signal[-1]
    # 2026-11-18 LuckyBoys "1안": 신호가 없으면 목록(객체 배열)이 들어 있는 마지막 응답부터 내려간다.
    # 한 주소(RPC)로 건수·코드값 같은 목록 없는 응답이 뒤에 오면 목록 클릭이 0번이 되는 문제 방지.
    with_lists = [item for item in calls if isinstance(item, dict) and find_lists(item.get("response"))]
    return with_lists[-1] if with_lists else calls[-1]


def start_page_is_weak(calls: Any, elements: Any, keyword: Any, min_score: Any) -> bool:
    """시작 페이지가 '목록 화면이 아닌' 약한 페이지인지 (2026-11-21 LuckyBoys "①").

    응답이 있어도 그 목록의 첫 항목과 맞는 화면 요소의 최고 점수가 min_score 미만이면 True → 메뉴를 따라간다.
    (메리츠 11/21 06:59: 회사소개 페이지 응답 best_scores=[0, 1], 메뉴 이동 없이 멈춤)
    응답이 없거나 문서(.pdf) 신호가 있으면 이 판정을 쓰지 않는다(False, 기존 조건이 처리).
    잘못된 입력(calls·elements 목록 아님, 키워드 빈 값, 점수 음수·bool·정수 아님) → ValueError.
    """
    if not isinstance(calls, list) or not isinstance(elements, list):
        raise ValueError("calls and elements must be lists")
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if isinstance(min_score, bool) or not isinstance(min_score, int) or min_score < 0:
        raise ValueError("min_score must be a non-negative int")
    if not calls or has_document_signal(calls, keyword):
        return False
    best = 0
    for _path, items in find_lists(pick_list_call(calls, keyword).get("response")):
        best = max([best] + [score_element(items[0], e) for e in elements])
    return best < min_score


def retry_on_navigation(evaluate: Any, wait_load: Any, tries: Any = 3) -> Any:
    """page.evaluate 를 감싸 '이동 중 실행 문맥이 사라짐' 오류면 로드 완료를 기다려 다시 부른다 (2026-11-22 17:06·17:12).

    다른 오류는 그대로 올린다. 잘못된 입력(호출 불가, tries 1 미만·bool) → ValueError.
    """
    if not callable(evaluate) or not callable(wait_load):
        raise ValueError("evaluate and wait_load must be callable")
    if isinstance(tries, bool) or not isinstance(tries, int) or tries < 1:
        raise ValueError("tries must be a positive int")

    def wrapped(*args: Any, **kwargs: Any) -> Any:
        for attempt in range(tries):
            try:
                return evaluate(*args, **kwargs)
            except Exception as error:  # noqa: BLE001 - 이동 중 오류만 다시 시도
                if "Execution context was destroyed" not in str(error) or attempt == tries - 1:
                    raise
                wait_load()
        return None
    return wrapped


def drop_toggle_links(links: Any, skip_words: Any) -> list[dict]:
    """메뉴 펼치기/접기 같은 토글 링크(글자에 skip_words 중 하나)를 시작 링크 후보에서 뺀다 (2026-11-22).

    왜: failhops_20261122T163534 에서 '공시실 펼치기/접기' 를 메뉴로 골라 이동 한도를 낭비했다.
    잘못된 입력(목록 아님, 빈 단어, 항목 dict 아님) → ValueError.
    """
    if not isinstance(links, list) or not isinstance(skip_words, list) \
            or not all(isinstance(w, str) and w for w in skip_words):
        raise ValueError("links must be a list and skip_words a list of non-empty text")
    if not all(isinstance(link, dict) for link in links):
        raise ValueError("each link must be a dict")
    return [link for link in links if not any(w in str(link.get("text") or "") for w in skip_words)]


def start_link_key(item: dict, page_url: str) -> str:
    """시도한 메뉴를 기억할 키. 진짜 주소면 그 주소, 같은 페이지 메뉴(#·javascript:)면 '현재 페이지|글자'."""
    href = str(item.get("href", ""))
    same_page = href.startswith("javascript:") or href.split("#")[0] == page_url.split("#")[0]
    return f"{page_url.split('#')[0]}|{_text(str(item.get('text') or ''))}" if same_page else href.split("#")[0]


def pick_start_link(links: Any, keywords: Any, host: Any, page_url: Any, tried: Any) -> dict | None:
    """목록을 부르지 않는 시작 페이지에서 다음에 누를 메뉴를 고른다 (2026-11-15 LuckyBoys "A+B·일반화").

    - 후보: 링크 글자에 keywords 중 하나가 있고, 같은 호스트(또는 javascript:/# 같은 페이지 메뉴)인 것
    - 우선순위: keywords 앞쪽 키워드 → 같은 순위면 화면에 먼저 나온 링크
    - 결과: {"index", "href", "text", "action": "goto"(진짜 주소) | "click"(같은 페이지 메뉴), "key"}
    - tried(start_link_key 목록)에 있는 후보는 다시 고르지 않는다. 없으면 None(추측 이동 없음).
    잘못된 입력: links 목록 아님 / keywords 비었거나 목록 아님 / host·page_url 비었음 → ValueError.
    모양이 잘못된 링크 항목(dict 아님, href·index 없음)은 건너뛴다.
    """
    if not isinstance(links, list):
        raise ValueError("links must be a list")
    if not isinstance(keywords, list) or not keywords or not all(isinstance(k, str) and k for k in keywords):
        raise ValueError("keywords must be a non-empty list of text")
    if not isinstance(host, str) or not host:
        raise ValueError("host must be non-empty text")
    if not isinstance(page_url, str) or not page_url:
        raise ValueError("page_url must be non-empty text")
    done = set(tried or [])
    best: tuple[int, int, dict] | None = None
    for order, item in enumerate(links):
        if not isinstance(item, dict) or not isinstance(item.get("href"), str) or not isinstance(item.get("index"), int):
            continue
        href = item["href"]
        parts = urllib.parse.urlsplit(href)
        if href.startswith("javascript:") or href.split("#")[0] == page_url.split("#")[0]:
            action = "click"                                  # 같은 페이지에서 스크립트가 여는 메뉴
        elif parts.scheme in ("http", "https") and parts.hostname == host:
            action = "goto"                                   # 같은 사이트의 진짜 주소
        else:
            continue                                          # 다른 사이트·이상한 주소는 제외
        text = _text(str(item.get("text") or ""))
        rank = next((i for i, k in enumerate(keywords) if _text(k) in text), None)
        key = start_link_key(item, page_url)
        if rank is None or key in done:
            continue
        if best is None or (rank, order) < best[:2]:
            best = (rank, order, {"index": item["index"], "href": href, "text": item.get("text"),
                                  "action": action, "key": key})
    return best[2] if best else None


_LAST_FAILED: dict = {}        # 2026-11-21 "⑤": 목록 단계 실패 직전 캡처(discover 가 failcapture 파일로 저장)
MAX_LIST_STOP_CHARS = 380      # 오류 문장 상한(auto 가 attempt['error'] 를 400자로 자르므로 그 안에 들어가게)
LIST_KEYS_MAX_LISTS, LIST_KEYS_MAX_KEYS, LIST_KEY_MAX_CHARS = 3, 4, 20   # 2026-11-18 "①안": 목록 키 증빙 상한


def _list_keys_text(list_keys: list) -> str:
    """[[경로, [키…]], …] → '경로(키,키) | 경로(키)'. 목록 3개·키 4개·키 20자까지만 적는다."""
    return " | ".join(f"{path}({','.join(k[:LIST_KEY_MAX_CHARS] for k in keys[:LIST_KEYS_MAX_KEYS])})"
                      for path, keys in list_keys[:LIST_KEYS_MAX_LISTS])


def _frame_url(request: Any) -> str:
    """요청을 보낸 페이지(프레임) 주소. 알 수 없으면 빈 문자열(2026-11-19 "④")."""
    try:
        return str(request.frame.url).split("#")[0]
    except Exception:  # noqa: BLE001 - 서비스 워커 등 프레임이 없는 요청
        return ""


# 2026-11-21 "⑤": Playwright 클릭 오류 문구 → 짧은 종류 이름(사이트와 무관한 라이브러리 문구)
_CLICK_ERROR_KINDS = (("intercepts pointer events", "intercepted"), ("not visible", "not_visible"),
                      ("outside of the viewport", "offscreen"), ("not attached", "detached"), ("detached", "detached"))


def click_error_note(element: Any, first_error: Any, second_error: Any) -> str:
    """실패한 클릭 한 건의 짧은 증빙 '요소 글자(12자):1차 오류/2차 오류' (2026-11-21 "⑤").

    오류 종류는 Playwright 오류 문구로 분류하고, 모르면 예외 이름을 쓴다. 잘못된 입력 → ValueError.
    """
    if not isinstance(element, dict):
        raise ValueError("element must be a dict")
    if not isinstance(first_error, BaseException) or not isinstance(second_error, BaseException):
        raise ValueError("errors must be exceptions")

    def kind(error: BaseException) -> str:
        message = str(error).lower()
        return next((name for text, name in _CLICK_ERROR_KINDS if text in message), type(error).__name__)

    label = _text(element.get("text"))[:12] or "?"
    return f"{label}:{kind(first_error)}/{kind(second_error)}"


def click_note(element: Any, url_changed: Any, popups: Any, requests: Any, json_calls: Any) -> str:
    """클릭 한 건 뒤에 일어난 일 '요소 글자(12자):url=Y/N,pop=N,req=N,json=N' (2026-11-21 "⑦").

    url_changed: 주소가 바뀌었는지, popups: 새로 열린 창 수, requests: 클릭 뒤 요청 수, json_calls: 새 JSON 응답 수.
    잘못된 입력(요소 dict 아님, url_changed bool 아님, 숫자가 음수·bool·정수 아님) → ValueError.
    """
    if not isinstance(element, dict):
        raise ValueError("element must be a dict")
    if not isinstance(url_changed, bool):
        raise ValueError("url_changed must be bool")
    for value in (popups, requests, json_calls):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("counts must be non-negative int")
    label = _text(element.get("text"))[:12] or "?"
    return f"{label}:url={'Y' if url_changed else 'N'},pop={popups},req={requests},json={json_calls}"


def is_skip_link(element: Any, skip_keywords: Any) -> bool:
    """건너뛰기 링크(요소 글자에 skip_link_keywords 중 하나, 대소문자 무시)인지 (2026-11-21).

    클릭 후보에서 아예 빼는 데 쓴다. 순서만 미루면(click_rank) 유일 후보일 때 그대로 클릭되기 때문.
    잘못된 입력(요소 dict 아님, 키워드 목록 아님·빈 키워드) → ValueError.
    """
    if not isinstance(element, dict):
        raise ValueError("element must be a dict")
    if not isinstance(skip_keywords, list) or not all(isinstance(w, str) and w for w in skip_keywords):
        raise ValueError("skip_keywords must be a list of non-empty text")
    text = _text(element.get("text")).lower()
    return any(w.lower() in text for w in skip_keywords)


def click_rank(element: Any, skip_keywords: Any) -> int:
    """클릭 후보 순서(2026-11-19 "②"): 0=먼저, 1=뒤로(화면에 안 보이거나 건너뛰기 링크 글자).

    javascript:void 링크 자체는 SPA 메뉴가 흔히 쓰므로 기준으로 삼지 않는다.
    잘못된 입력(요소 dict 아님, 키워드 목록 아님·빈 키워드) → ValueError.
    """
    if not isinstance(element, dict):
        raise ValueError("element must be a dict")
    if not isinstance(skip_keywords, list) or not all(isinstance(w, str) and w for w in skip_keywords):
        raise ValueError("skip_keywords must be a list of non-empty text")
    if element.get("hidden"):
        return 1
    text = _text(element.get("text")).lower()
    return 1 if any(w.lower() in text for w in skip_keywords) else 0


def describe_list_stop(keyword: Any, start_url: Any, hops: Any, chain_paths: Any, clicked_lists: Any,
                       lists_found: Any = None, best_scores: Any = None, click_failures: Any = None,
                       list_keys: Any = None, start_call_page: Any = None, click_errors: Any = None,
                       click_notes: Any = None, list_samples: Any = None) -> str:
    """목록 단계 실패 오류 문장(2026-11-16). 앞부분은 예전 문구 그대로라 실패 서명·분류가 바뀌지 않는다.

    붙이는 증빙: start(목록을 부른 페이지) · hops(메뉴 이동 기록) · chain(내려간 목록 응답 경로) · clicked_lists(클릭한 목록 수)
    잘못된 입력(빈 키워드, 주소 아님, 목록 아님, 음수·bool 클릭 수) → ValueError.
    """
    if not isinstance(keyword, str) or not keyword:
        raise ValueError("keyword must be non-empty text")
    if not isinstance(start_url, str) or not start_url:
        raise ValueError("start_url must be non-empty text")
    if not isinstance(hops, list) or not isinstance(chain_paths, list):
        raise ValueError("hops and chain_paths must be lists")
    if isinstance(clicked_lists, bool) or not isinstance(clicked_lists, int) or clicked_lists < 0:
        raise ValueError("clicked_lists must be a non-negative int")
    # 2026-11-18 LuckyBoys: 찾은 목록 수(lists_found)·목록별 최고 화면 점수(best_scores). 둘 다 주거나 둘 다 생략.
    if (lists_found is None) != (best_scores is None):
        raise ValueError("lists_found and best_scores must be given together")
    if lists_found is not None:
        if isinstance(lists_found, bool) or not isinstance(lists_found, int) or lists_found < 0:
            raise ValueError("lists_found must be a non-negative int")
        if not isinstance(best_scores, list) or any(
                isinstance(s, bool) or not isinstance(s, (int, float)) for s in best_scores):
            raise ValueError("best_scores must be a list of numbers")
    # 2026-11-18 "A안": 실패한 목록 클릭 수(선택). 주면 오류 문장에 남긴다.
    if click_failures is not None and (isinstance(click_failures, bool) or not isinstance(click_failures, int)
                                       or click_failures < 0):
        raise ValueError("click_failures must be a non-negative int")
    # 2026-11-18 "①안": 목록마다 [경로, 첫 항목 키 목록]. lists_found 와 함께만 준다.
    if list_keys is not None:
        if lists_found is None:
            raise ValueError("list_keys needs lists_found")
        if not isinstance(list_keys, list) or not all(
                isinstance(e, (list, tuple)) and len(e) == 2 and isinstance(e[0], str)
                and isinstance(e[1], list) and all(isinstance(k, str) for k in e[1]) for e in list_keys):
            raise ValueError("list_keys must be a list of [path, [key, ...]]")
    # 2026-11-19 "④": 시작 응답을 받은 페이지 주소(선택)
    if start_call_page is not None and (not isinstance(start_call_page, str) or not start_call_page):
        raise ValueError("start_call_page must be non-empty text")
    # 2026-11-21 "⑤": 실패한 클릭 이유 목록(선택)
    if click_errors is not None and (not isinstance(click_errors, list)
                                     or not all(isinstance(e, str) and e for e in click_errors)):
        raise ValueError("click_errors must be a list of non-empty text")
    # 2026-11-21 "⑦": 클릭 뒤 일어난 일 목록(선택)
    if click_notes is not None and (not isinstance(click_notes, list)
                                    or not all(isinstance(e, str) and e for e in click_notes)):
        raise ValueError("click_notes must be a list of non-empty text")
    # 2026-11-21 "④": 목록 첫 항목 값(선택)
    if list_samples is not None and (not isinstance(list_samples, list)
                                     or not all(isinstance(e, str) and e for e in list_samples)):
        raise ValueError("list_samples must be a list of non-empty text")
    hop_text = json.dumps([{"text": h.get("text"), "action": h.get("action")} for h in hops if isinstance(h, dict)],
                          ensure_ascii=False)
    if lists_found is not None:
        # 메뉴 이동(hops)이 길면 뒷부분이 380자 상한에 잘리므로 목록 증빙·클릭 수를 앞에 두고 hops 를 맨 뒤로 보낸다.
        text = (f"no '{keyword}' PDF reached within {_SETTINGS['max_depth']} clicks; start={start_url}; "
                f"{'' if start_call_page is None else f'start_call_page={start_call_page}; '}"
                f"lists_found={lists_found}; best_scores={best_scores}; clicked_lists={clicked_lists}; "
                f"{'' if click_failures is None else f'click_failures={click_failures}; '}"
                f"{'' if click_errors is None else 'click_errors=[' + ', '.join(e[:40] for e in click_errors[:3]) + ']; '}"
                f"{'' if click_notes is None else 'click_notes=[' + ', '.join(e[:60] for e in click_notes[:3]) + ']; '}"
                f"{'' if list_samples is None else 'list_samples=[' + ', '.join(s[:80] for s in list_samples[:2]) + ']; '}"
                f"{'' if list_keys is None else 'list_keys=' + _list_keys_text(list_keys) + '; '}"
                f"chain={[str(p) for p in chain_paths]}; hops={hop_text}")
        return text[:MAX_LIST_STOP_CHARS]
    text = (f"no '{keyword}' PDF reached within {_SETTINGS['max_depth']} clicks; start={start_url}; "
            f"hops={hop_text}; chain={[str(p) for p in chain_paths]}; clicked_lists={clicked_lists}")
    return text[:MAX_LIST_STOP_CHARS]


def capture_run(start: dict, keyword: str, choice: int = 0) -> dict:
    """시작 페이지 1개를 브라우저로 열어 '목록 클릭 → 다음 목록' 순서로 내려가며 요청을 기록한다.

    choice: 각 목록에서 몇 번째 항목을 클릭할지(재탐색 시 다른 항목으로 다시 시도).
    """
    from playwright.sync_api import sync_playwright

    host = urllib.parse.urlsplit(start["url"]).hostname
    calls: list[dict] = []
    other_requests: list[dict] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(user_agent=_SETTINGS["user_agent"], accept_downloads=True)
        page = context.new_page()
        # 2026-11-22: 메뉴 이벤트 클릭 뒤 이동 중 evaluate 가 깨지면 로드 완료 후 다시(최대 3번)
        page.evaluate = retry_on_navigation(page.evaluate, lambda: page.wait_for_load_state(
            "load", timeout=_SETTINGS["page_timeout_ms"]))

        def on_response(response) -> None:
            request = response.request
            if urllib.parse.urlsplit(request.url).hostname != host:
                return
            if request.resource_type in ("xhr", "fetch"):
                try:
                    data = response.json()
                except Exception:  # noqa: BLE001 - JSON이 아닌 응답(HTML 조각)은 목록 API가 아님
                    return
                content_type = request.headers.get("content-type", "")
                calls.append({"path": urllib.parse.urlsplit(request.url).path, "method": request.method,
                              "content_type": content_type,
                              "body": _parse_body(request.post_data, content_type), "response": data,
                              "page_url": _frame_url(request)})   # 2026-11-19 "④": 응답을 받은 페이지

        def on_request(request) -> None:
            # 다운로드는 폼 제출·새 창·XHR 확인 후 이동 등 방식이 다양하므로 같은 호스트 요청을 모두 기록한다.
            # 문서 서버가 별도 호스트일 수 있어 호스트 제한 없이 기록하고, 프로파일 생성 단계에서 호스트를 검사한다.
            if request.resource_type not in ("image", "stylesheet", "font", "media"):
                other_requests.append({"method": request.method, "url": request.url,
                                       "content_type": request.headers.get("content-type", ""),
                                       "post_data": request.post_data})

        console: list[str] = []
        response_types: dict[str, str] = {}

        def on_any_response(response) -> None:
            # 다운로드가 2단계(확인 페이지 → 실제 PDF)인 사이트를 판별하려고 응답 형식을 남긴다.
            response_types[response.url] = f"{response.status} {response.headers.get('content-type', '')}"

        page.on("response", on_response)
        context.on("response", on_any_response)
        context.on("request", on_request)
        page.on("console", lambda message: console.append(f"{message.type}: {message.text[:200]}"))
        page.on("dialog", lambda dialog: (console.append(f"dialog: {dialog.message[:200]}"), dialog.dismiss()))
        page.goto(start["url"], wait_until="networkidle", timeout=_SETTINGS["page_timeout_ms"])
        # 2026-11-15 LuckyBoys "A+B·일반화": 시작 페이지가 목록을 부르지 않으면(안내·공시실 첫 화면 등)
        # 같은 사이트 메뉴의 키워드 링크를 config 상한까지 따라간다(진짜 주소는 이동, # 메뉴는 클릭).
        tried_links: list[str] = []
        hops: list[dict] = []
        page_marks = [0]                  # 페이지마다 응답이 시작되는 위치(공통 데이터 판정용)
        went_home = False
        # 처음 연 페이지가 바로 목록을 부르면 예전처럼 멈춘다. 메뉴를 따라가는 중이면
        # 공통 데이터(여러 페이지 반복)를 뺀 응답에 문서(.pdf) 신호가 생길 때까지 계속 간다.
        # 2026-11-21 "①": 시작 페이지에 응답이 있어도 화면과 거의 안 맞으면(start_page_is_weak) 메뉴를 따라간다
        while ((not calls) or (hops and not has_document_signal(content_calls(calls, page_marks), keyword))
               or (not hops and start_page_is_weak(calls, page.evaluate(_COLLECT_JS, int(_SETTINGS["max_elements"])),
                                                   keyword, int(_SETTINGS["start_link_min_score"])))) \
                and len(hops) < int(_SETTINGS["start_link_max_hops"]):
            # 2026-11-22: 펼치기/접기 토글 링크는 빼고 고른다(config start_link_skip_keywords)
            links = drop_toggle_links(page.evaluate(_LINKS_JS, int(_SETTINGS["start_link_max_links"])),
                                      list(_SETTINGS["start_link_skip_keywords"]))
            picked = pick_start_link(links, list(_SETTINGS["start_link_keywords"]), host, page.url, tried_links)
            if picked is None and not went_home:
                # 고를 메뉴가 없으면 사이트 첫 화면으로 한 번 가서 이어 찾는다(주소는 현재 주소에서 만든다).
                went_home = True
                home = site_home(page.url)
                if home not in tried_links and home.split("#")[0] != page.url.split("#")[0]:
                    picked = {"index": -1, "href": home, "text": "(site home)", "action": "goto", "key": home}
            if picked is None:
                break
            tried_links.append(picked["key"])
            hops.append({"from": page.url, "text": picked["text"], "action": picked["action"],
                         # 2026-11-22 "메뉴 증빙": 이동 주소와, 이 화면에서 키워드가 든 링크 글자(최대 8개)
                         "href": str(picked.get("href") or "")[:120],
                         "keyword_links": [str(l.get("text"))[:20] for l in links if isinstance(l, dict)
                                           and any(k in str(l.get("text")) for k in _SETTINGS["start_link_keywords"])][:8]})
            page_marks.append(len(calls))
            try:
                if picked["action"] == "goto":
                    page.goto(picked["href"], wait_until="networkidle", timeout=_SETTINGS["page_timeout_ms"])
                else:
                    start_selector = f'[data-sps-start="{picked["index"]}"]'
                    try:
                        page.click(start_selector, timeout=_SETTINGS["click_wait_ms"])
                    except Exception:  # noqa: BLE001 - 2026-11-22: 숨은 하위 메뉴는 DOM click 이벤트로 한 번 더
                        page.dispatch_event(start_selector, "click")
                        # 17:06 'Execution context was destroyed': 이벤트 뒤 이동이 늦게 시작되므로 잠시 기다린 뒤 로드 완료를 기다린다
                        page.wait_for_timeout(int(_SETTINGS["click_wait_ms"]) // 5)
                        page.wait_for_load_state("load", timeout=_SETTINGS["page_timeout_ms"])
                    page.wait_for_load_state("networkidle", timeout=_SETTINGS["page_timeout_ms"])
            except Exception as error:  # noqa: BLE001 - 숨은 메뉴 등은 다음 후보로 넘어간다
                hops[-1]["error"] = f"{type(error).__name__}: {str(error)[:120]}"
        if not calls:
            browser.close()
            # 수리 단계가 원인을 알 수 있게 따라간 메뉴 기록을 오류에 남긴다.
            raise ValueError(f"start page made no JSON list request; hops={json.dumps(hops, ensure_ascii=False)[:300]}")
        if hops:
            start = {**start, "url": page.url.split("#")[0]}   # 프로파일 추론·Referer 는 목록을 부른 페이지 기준
        # 2026-11-15: 메뉴를 따라왔으면 공통 데이터를 뺀 응답 중 문서 신호가 있는 것부터 내려간다
        # (없으면 예전처럼 마지막 응답). 시작 페이지가 바로 목록을 불렀으면 page_marks 가 1개라 기존과 같다.
        chain = [pick_list_call(content_calls(calls, page_marks) or calls, keyword)]
        used_lists: set[str] = set()
        clicked_texts: set[str] = set()   # 2026-11-22 "⑨": 이미 클릭한 요소 글자(같은 항목 반복 클릭 방지)
        last_scores: list[Any] = []   # 2026-11-18: 마지막 단계에서 목록마다 가장 잘 맞은 화면 요소 점수(실패 증빙)
        click_failures = 0   # 2026-11-18 "A안": 실패한 목록 클릭 수(실패 증빙)
        click_errors: list[str] = []   # 2026-11-21 "⑤": 실패한 클릭 이유(요소 글자:1차/2차 오류)
        click_notes: list[str] = []    # 2026-11-21 "⑦": 클릭 뒤 일어난 일(주소 변화·새 창·요청 수)
        last_list_keys: list[Any] = []   # 2026-11-18 "①안": 마지막 단계 목록별 [경로, 첫 항목 키]
        last_list_samples: list[str] = []   # 2026-11-21 "④": 마지막 단계 목록별 첫 항목 값
        result: dict[str, Any] = {"start": start, "calls": chain, "choice": choice}
        for _depth in range(int(_SETTINGS["max_depth"])):
            current = chain[-1]
            found = pick_document_value(current["response"], keyword)
            # 문서 목록보다 앞에 아직 클릭하지 않은 목록(분류·상품)이 있으면 먼저 내려간다.
            # (첫 화면이 기본 상품의 문서를 미리 보여 주는 사이트에서 한 상품만 수집되는 오류 방지)
            if found:
                list_order = [p for p, _ in find_lists(current["response"])]
                earlier = list_order[:list_order.index(found[0])]
                # 2026-11-16: 같은 주소의 다른 목록(RPC 형태)을 구분하려고 주소+요청 본문 키를 쓴다.
                if any(f"{call_key(current)}::{p}" not in used_lists for p in earlier):
                    found = None
            # 2026-11-22 "⑧": 키워드로 못 찾았지만 응답에 .pdf 값이 있으면(파일명에 키워드 없음),
            # 글자에 키워드가 든 짧은 버튼을 눌러 보고 그 뒤 요청에 든 .pdf 값으로 필드를 확정한다.
            pre_target = None
            pre_twins: list[str] = []   # 2026-11-22 17:54: 버튼으로 확정한 파일의 쌍둥이 값(다운로드 요청 확인용)
            if not found:
                pdf_candidates = pdf_fields_with_twins(current["response"])   # 2026-11-22: 암호화 쌍둥이 값 포함
                if pdf_candidates:
                    # 2026-11-22 "⑩": 표 머리글·title·alt 까지 보는 전용 수집(요소 수 상한 max_elements 에 안 걸리게)
                    probe_records = page.evaluate(_DOC_BUTTONS_JS, int(_SETTINGS["document_button_scan_limit"]))
                    buttons = doc_buttons(probe_records, keyword, int(_SETTINGS["document_button_max_chars"]),
                                          int(_SETTINGS["document_button_label_max_chars"]))   # ⑩-2
                    # 2026-11-22 "⑨": 버튼 탐색 증빙(후보 .pdf 수, 찾은 버튼 글자 최대 5개)
                    probe = {"cands": len(pdf_candidates), "seen": len(probe_records),   # ⑩: 살펴본 요소 수
                             "buttons": [((_text(b.get("text")) or _text(b.get("label")))[:12] + "|" + _text(b.get("header"))[:8])
                                         for b in buttons[:5]],
                             "clicks": [], "matched": False}
                    probe["kw_nodes"] = page.evaluate(_KEYWORD_NODES_JS, keyword)   # ⑩-보강: 키워드 요소 증빙
                    _LAST_FAILED.setdefault("pdf_probe", []).append(probe)
                    for button in buttons[:int(_SETTINGS["document_button_candidates"])]:
                        probe_before = len(other_requests)
                        try:
                            with page.expect_download(timeout=_SETTINGS["click_wait_ms"]):
                                page.click(button["selector"], timeout=_SETTINGS["click_wait_ms"])   # ⑩
                        except Exception:  # noqa: BLE001 - 새 창·이동·클릭 실패도 요청 확인으로 판정
                            page.wait_for_timeout(3000)
                        probe["clicks"].append({"text": _text(button.get("text"))[:12],   # 2026-11-22 "⑨"
                                                "reqs": [str(r.get("url"))[:300] for r in other_requests[probe_before:]][:8]})
                        found = match_pdf_request(other_requests[probe_before:], pdf_candidates)
                        probe["matched"] = bool(found)
                        if found:
                            pre_target = button
                            pre_twins = next((list(c[3]) for c in pdf_candidates if tuple(c[:3]) == tuple(found)), [])
                            # 2026-11-22 18:05 'download request does not contain the file name': 요청에 실린 값이
                            # 쌍둥이(암호화본)이면 문서 값을 그 쌍둥이 필드·값으로 바꿔 프로파일 추론이 요청↔응답을 잇게 한다
                            sent = urllib.parse.unquote(" ".join(str(r.get("url")) + " " + str(r.get("post_data") or "")
                                                                  for r in other_requests[probe_before:]))
                            hit_twin = next((t for t in pre_twins if t and t in sent and found[2] not in sent), None)
                            if hit_twin:
                                twin_field = next((k for _p, its in find_lists(current["response"]) for it in its
                                                   for k, v in it.items() if _text(v) == hit_twin), found[1])
                                found = (found[0], twin_field, hit_twin)
                            break
            if found:
                _path, _field, file_name = found
                # 응답 직후 화면 그리기가 늦을 수 있어 잠시 다시 찾는다.
                target, elements = pre_target, []   # 2026-11-22 "⑧": 버튼을 이미 알면 그대로
                deadline = time.monotonic() + _SETTINGS["click_wait_ms"] / 1000
                while target is None and time.monotonic() < deadline:
                    elements = page.evaluate(_COLLECT_JS, int(_SETTINGS["max_elements"]))
                    target = next((e for e in elements
                                   if any(_text(v) == _text(file_name) for v in e["attrs"].values())
                                   or _text(e["text"]) == _text(file_name)), None)
                    if target is None:
                        page.wait_for_timeout(500)
                if target is None:
                    shown = [v for e in elements for v in e["attrs"].values() if str(v).lower().endswith(".pdf")][:5]
                    raise ValueError(f"document button for {file_name!r} was not on screen; "
                                     f"chain={[c['path'] for c in chain]}; pdf attrs on screen={shown}")
                before = len(other_requests)
                try:
                    with page.expect_download(timeout=_SETTINGS["click_wait_ms"]):
                        page.click(target.get("selector") or f'[data-sps-pick="{target["index"]}"]')   # ⑩
                except Exception:  # noqa: BLE001 - 다운로드 대신 새 창/이동으로 처리하는 사이트도 있다
                    page.wait_for_timeout(3000)
                quoted = {urllib.parse.quote(file_name, safe=""), urllib.parse.quote_plus(file_name), file_name}
                # 2026-11-22 17:54: 요청 본문 path= 에 암호화 쌍둥이 값이 실리는 사이트 → 쌍둥이도 다운로드 확인에 쓴다
                quoted |= {urllib.parse.quote(t, safe="") for t in pre_twins if t}
                download = next((r for r in other_requests[before:]
                                 if any(q in r["url"] for q in quoted)
                                 or any(_text(v) == _text(file_name) or _text(v) in pre_twins
                                        for v in parse_form_body(r["post_data"])[0].values())), None)
                if download is None:
                    seen = [{"method": r["method"], "url": r["url"][:200],
                             "post_data": (r["post_data"] or "")[:200]} for r in other_requests[before:]][:10]
                    raise ValueError("clicking the document did not produce a download request with the file name; "
                                     f"requests after click: {json.dumps(seen, ensure_ascii=False)}; "
                                     f"console: {json.dumps(console[-8:], ensure_ascii=False)}; target: {json.dumps(target, ensure_ascii=False)[:300]}")
                page.wait_for_timeout(3000)
                result["after_click"] = [{"method": r["method"], "url": r["url"][:300],
                                          "post_data": (r["post_data"] or "")[:300],
                                          "response": response_types.get(r["url"], "")}
                                         for r in other_requests[before:]][:15]
                raw_body = download.pop("post_data")
                if "json" in download["content_type"].lower():
                    download["body"], download["charset"] = _parse_body(raw_body, download["content_type"]), "utf-8"
                else:
                    download["body"], download["charset"] = parse_form_body(raw_body)
                result.update({"file_name": file_name, "download": download})
                browser.close()
                return result
            clicked = False
            last_scores = []
            last_list_keys = []
            last_list_samples = []
            for list_path, items in find_lists(current["response"]):
                key = f"{call_key(current)}::{list_path}"      # 2026-11-16: 주소+요청 본문 기준
                if key in used_lists:
                    continue
                elements = page.evaluate(_COLLECT_JS, int(_SETTINGS["max_elements"]))
                item = items[min(choice, len(items) - 1)]
                last_list_keys.append([list_path, [str(k) for k in item.keys()]])
                last_list_samples.append(list_sample_text(list_path, item))
                ranked = sorted(((score_element(item, e), e) for e in elements), key=lambda x: -x[0])
                last_scores.append(ranked[0][0] if ranked else 0)
                if not ranked or ranked[0][0] == 0:
                    continue
                count_before = len(calls)
                url_before = page.url                       # 2026-11-21 "⑦": 클릭 전 주소
                pages_before = len(page.context.pages)      # 클릭 전 열린 창 수
                requests_before = len(other_requests)       # 클릭 전 요청 수
                # 2026-11-18 LuckyBoys "A안": 클릭이 실패(시간 초과·가림 등)하면 멈추지 않고 다음 후보 요소로,
                # 후보가 모두 실패하면 다음 목록으로 넘어간다(건너뛰기 링크 등에서 탐색 전체가 멈추던 문제).
                # 2026-11-19 "②": 점수>0 후보 중 보이는 요소·일반 링크를 먼저(같은 순위 안에서는 점수 순서 유지)
                # 2026-11-21 "건너뛰기 링크 제외": skip_link_keywords 글자가 든 요소는 후보에서 아예 뺀다
                candidates = sorted([e for s, e in ranked if s > 0
                                     and not is_skip_link(e, _SETTINGS["skip_link_keywords"])
                                     and _text(e.get("text")) not in clicked_texts],   # 2026-11-22 "⑨"
                                    key=lambda e: click_rank(e, _SETTINGS["skip_link_keywords"]))
                candidates = candidates[:int(_SETTINGS["list_click_candidates"])]
                hit = False
                for element in candidates:
                    selector = f'[data-sps-pick="{element["index"]}"]'
                    try:
                        page.click(selector, timeout=_SETTINGS["click_wait_ms"])
                        hit = True
                        break
                    except Exception as first_error:  # noqa: BLE001 - 아래에서 강제 클릭으로 한 번 더
                        # 2026-11-21 "⑥": 다른 요소에 가려진 경우 등은 강제 클릭(force=True)을 한 번 더 시도
                        try:
                            page.click(selector, timeout=_SETTINGS["click_wait_ms"], force=True)
                            hit = True
                            break
                        except Exception as second_error:  # noqa: BLE001 - 실패 수·이유는 증빙에 남기고 다음 후보로
                            click_failures += 1
                            click_errors.append(click_error_note(element, first_error, second_error))
                if not hit:
                    continue
                if _text(element.get("text")):   # 2026-11-22 "⑨": 같은 글자 요소는 다시 누르지 않는다
                    clicked_texts.add(_text(element.get("text")))
                deadline = time.monotonic() + _SETTINGS["click_wait_ms"] / 1000
                while len(calls) == count_before and time.monotonic() < deadline:
                    page.wait_for_timeout(200)
                click_notes.append(click_note(element, page.url != url_before,
                                              max(0, len(page.context.pages) - pages_before),
                                              max(0, len(other_requests) - requests_before),
                                              max(0, len(calls) - count_before)))
                used_lists.add(key)
                if len(calls) > count_before:
                    page.wait_for_timeout(500)
                    chain.append(calls[-1])
                    clicked = True
                    break
            if not clicked:
                break
        browser.close()
    _LAST_FAILED["hops"] = hops   # 2026-11-22 "메뉴 증빙": 따라간 메뉴 기록(failhops_*.json)
    _LAST_FAILED["calls"] = calls[:60]   # 2026-11-21 "⑤": 클릭 뒤 받은 JSON 을 나중에 볼 수 있게(최대 60개)
    # 2026-11-16 LuckyBoys "목록 단계에서 남는 증빙": 어느 페이지에서 어떤 목록을 따라 내려갔는지 오류에 남긴다.
    message = describe_list_stop(keyword, start["url"], hops, [c.get("path") for c in chain], len(used_lists),
                                        lists_found=len(list(find_lists(chain[-1]["response"]))),
                                        best_scores=last_scores, click_failures=click_failures,
                                        list_keys=last_list_keys,
                                        start_call_page=str(chain[0].get("page_url") or "?"),
                                        click_errors=click_errors, click_notes=click_notes,
                                        list_samples=last_list_samples)
    # 2026-11-22 "⑨": 버튼 탐색 증빙을 앞부분('no ... clicks; ' 바로 뒤)에 넣는다(잘림 방지, 앞 문구는 그대로)
    head = f"no '{keyword}' PDF reached within {_SETTINGS['max_depth']} clicks; "
    raise ValueError((head + probe_summary(_LAST_FAILED.get("pdf_probe", [])) + message[len(head):])[:MAX_LIST_STOP_CHARS])


# ---------------------------------------------------------------------------
# 실검증 (엔진으로 1경로를 끝까지 따라가 PDF 1건 임시 다운로드 후 삭제)
# ---------------------------------------------------------------------------
def _load_engine():
    spec = importlib.util.spec_from_file_location("catalog_engine_for_autodiscover", ENGINE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate_live(profile: dict) -> dict:
    """시드(시작 페이지)마다 각 단계 첫 항목을 따라가 문서 1건을 받아 PDF 검증한다. 파일은 남기지 않는다."""
    engine = _load_engine()
    engine.validate_profile(profile)
    client = engine.SiteClient(profile)
    report: dict[str, Any] = {"profile": profile["name"], "checked_kst": now_kst_iso(), "seeds": []}
    document = profile["document"]
    for seed in engine.collect_seeds(client, profile):
        ctx, counts = dict(seed), []
        items: list = []
        for step in profile["steps"]:
            items = engine.list_at(client.fetch_json(engine.render(step["url"], ctx),
                                                     engine.render(step["body"], ctx)), step["list_path"])
            if not items:
                raise ValueError(f"empty list at {step['url']} for seed {seed}")
            counts.append(len(items))
            if step is not profile["steps"][-1]:
                ctx.update({var: items[0].get(field) for var, field in step["export"].items()})
        # 마지막 목록에서 문서 몇 건을 차례로 시도한다(사이트에 손상 파일이 섞여 있을 수 있음).
        # 한 건이라도 정상 PDF면 이 시작 페이지는 통과, 모두 실패하면 파일별 원인을 남기고 실패.
        last = profile["steps"][-1]
        tried = []
        passed = None
        for item in items[: int(_SETTINGS["validate_documents_per_seed"])]:
            row = {**ctx, **{var: item.get(field) for var, field in last["export"].items()}}
            try:
                file_name = engine.safe_pdf_name(row.get(document["file_var"]))
                url, form = engine.document_request(document, file_name)
                work = Path(tempfile.mkdtemp(prefix="sps_autodiscover_"))
                try:
                    info = client.download(url, work / file_name, form, document.get("body_charset", "utf-8"))
                finally:
                    shutil.rmtree(work, ignore_errors=True)
                passed = {"file": file_name, **info}
                break
            except Exception as error:  # noqa: BLE001 - 다음 문서로 계속 시도
                tried.append({"file": row.get(document["file_var"]), "error": f"{type(error).__name__}: {str(error)[:200]}"})
        entry = {"seed": seed, "list_sizes": counts, "failed_tries": tried, "passed": passed}
        report["seeds"].append(entry)
        if passed is None:
            raise ValueError(f"no valid document for seed {seed}: {json.dumps(tried, ensure_ascii=False)[:600]}")
    report["ok"] = True
    return report


# ---------------------------------------------------------------------------
# 실행 모드
# ---------------------------------------------------------------------------
def _work_dir(name: str) -> Path:
    path = Path(str(config.OUTPUT_PATH)) / str(_SETTINGS["work_subdir"]) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def _profile_path(name: str) -> Path:
    return Path(config.PUBLIC_DOCUMENT_COLLECTOR["profile_dir"]) / f"{name}.json"


def discover(name: str, start_urls: list[dict], keyword: str, choice: int) -> dict:
    """모든 시작 페이지를 캡처하고 프로파일 후보를 추론한다(저장 안 함). 캡처는 증빙으로 남긴다."""
    if not start_urls:
        raise ValueError("start_urls is required")
    hosts = {urllib.parse.urlsplit(s["url"]).hostname for s in start_urls}
    if len(hosts) != 1 or None in hosts:
        raise ValueError("all start_urls must be absolute URLs on one host")
    work = _work_dir(name)
    _LAST_FAILED.pop("pdf_probe", None)   # 2026-11-22 "⑨": 이전 실행의 버튼 탐색 기록 초기화
    try:
        runs = [capture_run(start, keyword, choice) for start in start_urls]
    except Exception:
        # 2026-11-21 "⑤": 실패해도 마지막 캡처(요청·응답)를 남겨 클릭 뒤 받은 JSON 을 확인할 수 있게 한다
        if _LAST_FAILED.get("calls"):
            stamp = now_kst_iso().replace(":", "").replace("-", "")[:15]
            write_json_atomic(work / f"failcapture_{stamp}_choice{choice}.json", _LAST_FAILED.pop("calls"))
        if _LAST_FAILED.get("hops"):   # 2026-11-22 "메뉴 증빙"
            hop_stamp = now_kst_iso().replace(":", "").replace("-", "")[:15]
            write_json_atomic(work / f"failhops_{hop_stamp}_choice{choice}.json", _LAST_FAILED.pop("hops"))
        if _LAST_FAILED.get("pdf_probe"):   # 2026-11-22 "⑨": 버튼 탐색 상세(누른 글자·그 뒤 요청)
            probe_stamp = now_kst_iso().replace(":", "").replace("-", "")[:15]
            write_json_atomic(work / f"failprobe_{probe_stamp}_choice{choice}.json", _LAST_FAILED.pop("pdf_probe"))
        raise
    stamp = now_kst_iso().replace(":", "").replace("-", "")[:15]
    write_json_atomic(work / f"capture_{stamp}_choice{choice}.json", runs)
    base = urllib.parse.urlsplit(start_urls[0]["url"])
    candidate = infer_profile(name, f"{base.scheme}://{base.netloc}", runs, keyword)
    write_json_atomic(work / f"candidate_{stamp}_choice{choice}.json", candidate)
    return candidate


def classify_failure(error_text: str) -> str:
    """실패를 retryable(다른 항목으로 재시도 가치 있음) / systematic(처음 보는 유형)으로 나눈다.

    기준은 config.PROFILE_AUTODISCOVER['retryable_error_patterns']뿐이다. 목록에 없는 오류는
    항목을 바꿔도 같은 결과가 나올 가능성이 높으므로(이번 세션 실측: 4종 모두 3회 동일 실패) systematic.
    """
    return "retryable" if any(re.search(p, error_text) for p in _SETTINGS["retryable_error_patterns"]) \
        else "systematic"


def failure_signature(error_text: str) -> str:
    """같은 종류의 오류인지 비교하는 서명. 숫자·따옴표 값(파일명, 난수 등)은 지운다."""
    return re.sub(r"'[^']*'|\"[^\"]*\"|\d+", "_", error_text)[:300]


def _record_failure(name: str, attempt: dict, category: str) -> dict:
    """새 유형 실패의 증빙(오류·시도·시각)을 파일로 남기고 요약을 돌려준다(수리 단계의 입력)."""
    stamp = now_kst_iso().replace(":", "").replace("-", "")[:15]
    path = _work_dir(name) / f"failure_{stamp}_choice{attempt['choice']}.json"
    write_json_atomic(path, {"name": name, "category": category, "error": attempt["error"],
                             "signature": failure_signature(attempt["error"]), "attempt": attempt,
                             "recorded_kst": now_kst_iso()})
    return {"category": category, "error": attempt["error"], "evidence": str(path)}


def auto(request: dict) -> dict:
    """저장된 프로파일 검증 → 실패/없음이면 재탐색(choice 0,1,2…)→검증 → apply면 저장."""
    name = request["name"]
    report: dict[str, Any] = {"mode": "auto", "name": name, "attempts": []}
    path = _profile_path(name)
    # 재탐색 입력(시작 URL·문서 키워드)은 요청 → 저장된 프로파일의 autodiscover 블록 순으로 쓴다.
    # 그래서 수집기 self_heal은 이름만으로 사람 도움 없이 다시 탐색할 수 있다.
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    saved_inputs = existing.get("autodiscover", {}) if isinstance(existing, dict) else {}
    start_urls = request.get("start_urls") or saved_inputs.get("start_urls", [])
    keyword = request.get("document_keyword") or saved_inputs.get("document_keyword", "약관")
    if path.exists():
        try:
            report["existing"] = validate_live(existing)
            report["result"] = "EXISTING_PROFILE_VALID"
            return report
        except Exception as error:  # noqa: BLE001 - 사이트가 바뀌었으면 재탐색으로 넘어간다
            report["existing_error"] = f"{type(error).__name__}: {str(error)[:300]}"
    # 입력 오류(시작 URL 없음)는 사이트 실패가 아니므로 탐색·유형 분류 전에 걸러 FAILED로 보고한다.
    if not start_urls:
        report["attempts"].append({"choice": 0, "category": "input",
                                   "error": "ValueError: start_urls is required (request or saved autodiscover)"})
        report["result"] = "FAILED"
        return report
    for choice in range(int(_SETTINGS["max_attempts"])):
        attempt: dict[str, Any] = {"choice": choice}
        try:
            candidate = discover(name, start_urls, keyword, choice)
            attempt["validation"] = validate_live(candidate)
            # 다음 self_heal 재탐색에 쓸 입력을 프로파일에 함께 남긴다(엔진은 이 키를 쓰지 않음).
            candidate["autodiscover"] = {"start_urls": start_urls, "document_keyword": keyword}
            if request.get("apply"):
                if path.exists():
                    backup = path.with_name(f"{path.stem}_BACKUP_{now_kst_iso()[:19].replace('-', '').replace(':', '').replace('T', '_')}.json")
                    shutil.copy2(path, backup)
                    attempt["backup"] = str(backup)
                write_json_atomic(path, candidate)
                attempt["saved"] = str(path)
            attempt["profile"] = candidate
            report["attempts"].append(attempt)
            report["result"] = "DISCOVERED_AND_VALID" + ("_SAVED" if request.get("apply") else "_NOT_SAVED")
            return report
        except Exception as error:  # noqa: BLE001 - 유형을 보고 재탐색 여부 결정
            attempt["error"] = f"{type(error).__name__}: {str(error)[:400]}"
            attempt["category"] = classify_failure(attempt["error"])
            report["attempts"].append(attempt)
            # 처음 보는 유형 → 재시도해도 같은 결과이므로 즉시 멈추고 증빙을 남긴다.
            if attempt["category"] == "systematic":
                report["failure"] = _record_failure(name, attempt, "systematic")
                report["result"] = "NEEDS_NEW_RULE"
                return report
            # 재시도형이라도 직전과 같은 오류면 항목 문제가 아니다 → 즉시 멈춤.
            previous = report["attempts"][-2] if len(report["attempts"]) > 1 else None
            if previous and failure_signature(previous.get("error", "")) == failure_signature(attempt["error"]):
                report["failure"] = _record_failure(name, attempt, "repeated")
                report["result"] = "NEEDS_NEW_RULE"
                return report
    report["result"] = "FAILED"
    return report


def main() -> None:
    request = json.loads(sys.stdin.read() or "{}")
    mode = request.get("mode")
    name = request.get("name")
    if mode not in {"auto", "discover", "validate"}:
        raise ValueError("mode must be auto|discover|validate")
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise ValueError("name must match [a-z0-9_]{1,64}")
    if mode == "validate":
        result = validate_live(json.loads(_profile_path(name).read_text(encoding="utf-8")))
    elif mode == "discover":
        result = discover(name, request.get("start_urls", []), request.get("document_keyword", "약관"),
                          int(request.get("choice", 0)))
    else:
        result = auto(request)
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
