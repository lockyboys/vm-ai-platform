"""증빙 규칙 반복 실행기 (LuckyBoys 2026-11-21 "수정사항 만나면 어떻게 하는지 로직으로 구현, 고쳐질 때까지 반복").

무엇을 하나
    11/16~11/21 사람이 손으로 하던 일 = "탐색 실패 오류의 증빙(lists_found·click_failures·click_notes …)을 읽고
    → 원인 판정 → 다음 조치"를 config.EVIDENCE_RULE_LOOP["rules"] 규칙표로 만들어 자동으로 되풀이한다.

    1회차: 목록 탐색(profile_autodiscover.auto) 실행
      ├ 성공(DISCOVERED_AND_VALID…/EXISTING_PROFILE_VALID) → 멈춤(SUCCESS)
      └ 실패 → 오류 증빙 해석(parse_evidence) → 첫 번째로 맞는 규칙(pick_rule)
           ├ 조치 'set'  → 실행 옵션(PROFILE_AUTODISCOVER 사본)만 바꾸고 다음 회차
           ├ 조치 'stop' → 소스 수정이 필요한 유형 → 제안과 함께 멈춤(NEEDS_SOURCE_CHANGE)
           └ 맞는 규칙 없음 → 멈춤(NO_RULE)
    상한: config 의 max_rounds(사용자 결정 10회). 옵션이 상한(max)에 닿은 규칙은 건너뛴다.

안전 경계
    - 소스 코드는 고치지 않는다. 옵션은 이 프로세스 안의 사본만 바꾸고 config.py 파일은 건드리지 않는다
      (성공하면 최종 옵션 값을 보고서에 남겨 사람이 config 반영 여부를 정한다).
    - 사이트 이름·주소는 소스에 없다. 시작 주소는 수집기 온보딩 증빙(onboard_search.json)·저장 프로파일에서 읽는다.
    - 회차마다 보고서(harness/reports/evidence_rule_loop/<이름>/loop_<시각>.json)를 남긴다.

실행
    표준입력 JSON: {"name": "meritz", "document_keyword": "약관", "dry_run": true}
      dry_run=true  : 브라우저 없이 최근 실패 증빙 1건에 어떤 규칙이 맞는지만 보여 준다.
      dry_run=false : 실제로 반복 실행한다(브라우저 사용, 회차당 수 분).
"""
from __future__ import annotations

import copy
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402  루트 공통 설정(일반 지침 4번)
from common.common_function import now_kst_iso, write_json_atomic  # noqa: E402

_LOOP = config.EVIDENCE_RULE_LOOP
EXPLORER_PATH = ROOT / "FastAPI/LangGraph/Agent_Import_PFDs/profile_autodiscover.py"
SUCCESS_PREFIXES = ("DISCOVERED_AND_VALID", "EXISTING_PROFILE_VALID")
NAME_PATTERN = re.compile(r"[a-z0-9_]{1,64}")
_OPS = {"==": lambda a, b: a == b, ">": lambda a, b: a > b, "<": lambda a, b: a < b,
        ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
# 클릭 증빙 한 건: '글자:url=Y,pop=0,req=3,json=0'
_NOTE_PATTERN = re.compile(r"^(?P<label>.*):url=(?P<url>[YN]),pop=(?P<pop>\d+),req=(?P<req>\d+),json=(?P<json>\d+)$")


# ---------------------------------------------------------------------------
# 1) 증빙 해석
# ---------------------------------------------------------------------------
def _bracket_items(text: str, key: str) -> list[str]:
    """'key=[a, b, c]' 의 항목 목록. 없으면 빈 목록."""
    # 2026-11-21 "⑤": 오류 문장이 380자에서 잘려 닫는 괄호가 없어도 읽는다(마지막 잘린 항목은 형식 검사에서 빠짐)
    match = re.search(rf"{key}=\[([^\]]*)(?:\]|$)", text)
    if not match or not match.group(1).strip():
        return []
    return [item.strip() for item in match.group(1).split(", ") if item.strip()]


def _int_field(text: str, key: str) -> int | None:
    """'key=숫자' 값. 없으면 None."""
    match = re.search(rf"\b{key}=(\d+)", text)
    return int(match.group(1)) if match else None


def parse_evidence(error_text: Any, skip_keywords: Any) -> dict:
    """탐색 실패 오류 문장 → 규칙 판정용 숫자 묶음.

    결과 키: lists_found·clicked_lists·click_failures(없으면 -1), best_score_max,
            notes(클릭 건수)·notes_json·notes_requests·notes_popups·notes_url_changed·notes_skip(건너뛰기 링크 클릭 수)
    잘못된 입력(문자열 아님·빈 값, 키워드 목록 아님) → ValueError.
    """
    if not isinstance(error_text, str) or not error_text:
        raise ValueError("error_text must be non-empty text")
    if not isinstance(skip_keywords, list) or not all(isinstance(w, str) and w for w in skip_keywords):
        raise ValueError("skip_keywords must be a list of non-empty text")
    scores = [float(s) for s in _bracket_items(error_text, "best_scores") if re.fullmatch(r"-?\d+(\.\d+)?", s)]
    notes = [m for m in (_NOTE_PATTERN.match(n) for n in _bracket_items(error_text, "click_notes")) if m]
    lowered = [w.lower() for w in skip_keywords]
    result = {key: (_int_field(error_text, key) if _int_field(error_text, key) is not None else -1)
              for key in ("lists_found", "clicked_lists", "click_failures")}
    result.update({
        "best_score_max": max(scores) if scores else -1,
        "notes": len(notes),
        "notes_json": sum(int(m["json"]) for m in notes),
        "notes_requests": sum(int(m["req"]) for m in notes),
        "notes_popups": sum(int(m["pop"]) for m in notes),
        "notes_url_changed": sum(1 for m in notes if m["url"] == "Y"),
        "notes_skip": sum(1 for m in notes if any(w in m["label"].lower() for w in lowered)),
    })
    return result


# ---------------------------------------------------------------------------
# 2) 규칙 고르기·옵션 바꾸기
# ---------------------------------------------------------------------------
def rule_matches(rule: dict, evidence: dict) -> bool:
    """규칙의 when 조건([필드, 연산자, 값] 목록)이 모두 맞는지. 모르는 필드·연산자 → ValueError."""
    for field, op, value in rule["when"]:
        if field not in evidence:
            raise ValueError(f"unknown evidence field: {field}")
        if op not in _OPS:
            raise ValueError(f"unknown operator: {op}")
        if not _OPS[op](evidence[field], value):
            return False
    return True


def next_value(rule: dict, settings: dict) -> Any:
    """'set' 규칙을 적용했을 때의 새 값. 이미 상한이면 None(이 규칙은 건너뜀)."""
    current = settings[rule["setting"]]
    if rule["op"] == "add":
        new = current + rule["value"]
    elif rule["op"] == "mul":
        new = int(current * rule["value"])
    else:
        raise ValueError(f"unknown op: {rule['op']}")
    new = min(new, rule["max"])
    return None if new == current else new


def pick_rule(evidence: dict, settings: dict, rules: list) -> tuple[dict | None, Any]:
    """조건이 맞는 첫 규칙과 (set 이면) 새 값. stop 규칙은 (규칙, None). 없으면 (None, None)."""
    for rule in rules:
        if not rule_matches(rule, evidence):
            continue
        if rule["action"] == "stop":
            return rule, None
        value = next_value(rule, settings)
        if value is not None:                 # 상한에 닿았으면 다음 규칙을 본다
            return rule, value
    return None, None


# ---------------------------------------------------------------------------
# 3) 반복 실행
# ---------------------------------------------------------------------------
def last_error(report: dict) -> str:
    """auto() 보고서의 마지막 시도 오류. 없으면 빈 문자열."""
    attempts = report.get("attempts") or []
    return str(attempts[-1].get("error", "")) if attempts else ""


def run_loop(name: str, runner: Callable[[dict], dict], settings: dict, rules: list,
             skip_keywords: list, max_rounds: int) -> dict:
    """규칙 반복 본체. runner(settings) 는 탐색 1회를 돌려 auto() 보고서를 돌려준다(테스트에서 가짜로 바꿈)."""
    if not isinstance(max_rounds, int) or isinstance(max_rounds, bool) or max_rounds < 1:
        raise ValueError("max_rounds must be a positive int")
    settings = copy.deepcopy(settings)
    loop: dict[str, Any] = {"name": name, "started_kst": now_kst_iso(), "rounds": []}
    for number in range(1, max_rounds + 1):
        report = runner(settings)
        row: dict[str, Any] = {"round": number, "result": report.get("result")}
        loop["rounds"].append(row)
        if str(report.get("result", "")).startswith(SUCCESS_PREFIXES):
            loop.update(result="SUCCESS", final_settings=settings)
            return loop
        error = last_error(report)
        row["error"] = error[:400]
        if not error:
            loop["result"] = "NO_EVIDENCE"           # 오류 증빙이 없으면 판단 불가 → 멈춤
            return loop
        row["evidence"] = evidence = parse_evidence(error, skip_keywords)
        rule, value = pick_rule(evidence, settings, rules)
        if rule is None:
            loop["result"] = "NO_RULE"
            return loop
        row["rule"] = rule["name"]
        if rule["action"] == "stop":
            loop.update(result="NEEDS_SOURCE_CHANGE", proposal=rule["proposal"])
            return loop
        row["change"] = {rule["setting"]: [settings[rule["setting"]], value]}
        settings[rule["setting"]] = value           # 다음 회차에 쓸 옵션
    loop.update(result="MAX_ROUNDS", final_settings=settings)
    return loop


# ---------------------------------------------------------------------------
# 4) 실제 실행 연결(탐색기·시작 주소·증빙)
# ---------------------------------------------------------------------------
def _load_explorer():
    """탐색기 모듈을 파일 경로로 불러온다(패키지 아님)."""
    spec = importlib.util.spec_from_file_location("profile_autodiscover_loop", EXPLORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def start_urls_for(name: str) -> list:
    """시작 주소: 수집기 온보딩 증빙 → 저장 프로파일 순. 사이트 주소를 소스에 두지 않는다."""
    out = Path(str(config.OUTPUT_PATH)) / str(config.PUBLIC_DOCUMENT_COLLECTOR["output_subdir"]) / name
    onboard = out / "onboard_search.json"
    if onboard.is_file():
        data = json.loads(onboard.read_text(encoding="utf-8"))
        if data.get("start_urls"):
            return data["start_urls"]
    profile = Path(config.PUBLIC_DOCUMENT_COLLECTOR["profile_dir"]) / f"{name}.json"
    if profile.is_file():
        return (json.loads(profile.read_text(encoding="utf-8")).get("autodiscover") or {}).get("start_urls", [])
    return []


def latest_failure_error(name: str) -> str:
    """dry-run 용: 탐색기 증빙 폴더의 가장 최근 failure_*.json 오류."""
    work = Path(str(config.OUTPUT_PATH)) / str(config.PROFILE_AUTODISCOVER["work_subdir"]) / name
    files = sorted(work.glob("failure_*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")).get("error", "") if files else ""


def main() -> None:
    """표준입력 요청을 받아 dry-run(규칙 판정만) 또는 실제 반복을 수행하고 JSON 보고서를 출력한다."""
    request = json.loads(sys.stdin.read() or "{}")
    name = request.get("name")
    if not isinstance(name, str) or not NAME_PATTERN.fullmatch(name):
        raise ValueError("name must match [a-z0-9_]{1,64}")
    keyword = request.get("document_keyword", "약관")
    skip = list(config.PROFILE_AUTODISCOVER["skip_link_keywords"])
    rules = _LOOP["rules"]
    if request.get("dry_run", True):
        error = latest_failure_error(name)
        evidence = parse_evidence(error, skip) if error else {}
        rule, value = pick_rule(evidence, dict(config.PROFILE_AUTODISCOVER), rules) if evidence else (None, None)
        print(json.dumps({"dry_run": True, "error": error[:400], "evidence": evidence,
                          "rule": rule and rule["name"], "new_value": value,
                          "proposal": rule and rule.get("proposal")}, ensure_ascii=False, indent=1))
        return
    # 2026-11-21 "A안": 요청에 start_urls 를 주면 그것을 쓴다(사이트 주소는 실행 요청 데이터로만 받고 소스에 두지 않음)
    starts = request.get("start_urls") or start_urls_for(name)
    if not starts:
        raise ValueError("no start_urls (onboard_search.json / saved profile)")
    explorer = _load_explorer()

    def runner(settings: dict) -> dict:
        explorer._SETTINGS = settings                 # 이 프로세스 안의 사본만 바꾼다(config.py 파일 그대로)
        try:
            return explorer.auto({"name": name, "start_urls": starts, "document_keyword": keyword, "apply": True})
        except Exception as error:  # noqa: BLE001 - 회차 실패도 증빙으로 남기고 규칙 판정으로 넘긴다
            return {"result": "ERROR", "attempts": [{"error": f"{type(error).__name__}: {str(error)[:400]}"}]}

    loop = run_loop(name, runner, dict(config.PROFILE_AUTODISCOVER), rules, skip, int(_LOOP["max_rounds"]))
    loop["ended_kst"] = now_kst_iso()
    report_dir = Path(str(_LOOP["report_dir"])) / name
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"loop_{now_kst_iso()[:19].replace('-', '').replace(':', '').replace('T', '_')}.json"
    write_json_atomic(path, loop)
    loop["report"] = str(path)
    print(json.dumps(loop, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()
