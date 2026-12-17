"""유튜브 일괄 분석. 한 번에 한 영상만 처리하고 완료한 단계만 원자적으로 캐시한다."""

import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path

from contextlib import nullcontext
from filelock import FileLock
from langgraph.graph import StateGraph, START, END
from .state import VideoState
from .settings import get_settings
from .source import captions, media, pause, prepare_media
from .request import batch
from .audio import analyze_audio
from .vision import analyze_frames
from .web_search import search_evidence, WebSearchUnavailable


def store_root():
    return Path(get_settings()["base_dir"]) / ".sps-video-v1"


def highlights(cues):
    """반복되는 단어를 많이 포함한 구간을 시간순으로 제시한다. 생성 요약과 구분한다."""
    tokens = [set(re.findall(r"[가-힣A-Za-z0-9]{2,}", c["text"].lower())) for c in cues]
    freq = Counter(w for group in tokens for w in group)

    def score(i):
        return sum(freq[w] for w in tokens[i]) / max(1, len(tokens[i])) ** 0.5

    best = sorted(range(len(cues)), key=score, reverse=True)[:5]
    return [
        {"start": cues[i]["start"], "text": cues[i]["text"][:240]} for i in sorted(best)
    ]


def cached(root, name, fn):
    # 예외가 발생하면 캐시를 만들지 않는다. 재실행 시 실패 지점부터 다시 처리한다.
    path = root / (name + ".json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf8"))
    value = fn()
    with tempfile.NamedTemporaryFile(
        dir=root, mode="w", encoding="utf8", delete=False
    ) as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(f.name, path)
    return value


def one(graph_input, root, prepared=None, kind="youtube"):
    key = graph_input["video_id"]
    report = {
        "video_id": key,
        "source_kind": kind,
        "url": "https://www.youtube.com/watch?v=" + key if kind == "youtube" else None,
        "status": "failed",
        "scope": "none",
        "verification_status": "미확인",
        "content_verified": False,
        "evidence": [],
        "evidence_count": 0,
    }
    stage = "captions"

    def fetch(s):
        def load_cues():
            rows = captions(key)
            if not rows:
                raise ValueError("empty captions")
            return rows

        try:
            cues = cached(root, "captions", load_cues)
        except Exception as exc:
            report["caption_error"] = type(exc).__name__
            if not s["visual"]:
                raise
            cues = []
        if cues:
            report.update(
                scope="captions_only", segments=len(cues), highlights=highlights(cues)
            )
        return {"cues": cues}

    def download(s):
        nonlocal stage
        stage = "media"
        return prepared if prepared is not None else media(key)

    def audio(s):
        nonlocal stage
        stage = "audio"

        def transcribe():
            text = analyze_audio(s)["transcript"].strip()
            if not text:
                raise ValueError("empty audio")
            return text

        text = cached(root, "audio-" + s["video_hash"], transcribe)
        report.update(scope="audio_only", audio_excerpt=text[:500])
        return {"transcript": text}

    def vision(s):
        nonlocal stage
        stage = "vision"

        def inspect():
            text = analyze_frames(s)["vision_result"].strip()
            if not text:
                raise ValueError("empty frames")
            return text

        text = cached(root, "vision-" + s["video_hash"], inspect)
        report.update(
            scope="captions_and_frames" if s["cues"] else ("audio_and_frames" if s.get("transcript") else "frames_only"),
            vision_result=text,
        )
        return {"vision_result": text}

    def research(s):
        nonlocal stage
        stage = "search"

        # 1개 질의 실패 시 이미 성공한 질의는 다음 실행에서 다시 과금하지 않는다.
        def lookup(q):
            items = search_evidence(q)
            if not isinstance(items, list) or any(
                not isinstance(i, dict) or not i.get("source_url") for i in items
            ):
                raise TypeError("invalid evidence")
            return items

        for query in s["queries"]:
            name = "query-" + hashlib.sha256(query.encode()).hexdigest()
            report["evidence"].extend(cached(root, name, lambda: lookup(query)))
            report["evidence_count"] = len(report["evidence"])
        if report["evidence"]:
            report["verification_status"] = "검증 필요"
        return {"evidence": report["evidence"]}

    def finish(s):
        report["status"] = "ok"
        return {"report": report}

    # 자막이 있으면 음성 재전송을 생략한다. 화면은 명시적으로 요청한 경우만 처리한다.
    g = StateGraph(VideoState)
    for name, fn in [
        ("captions", fetch),
        ("media", download),
        ("audio", audio),
        ("vision", vision),
        ("search", research),
        ("report", finish),
    ]:
        g.add_node(name, fn)
    g.add_edge(START, "captions" if prepared is None else "media")
    g.add_conditional_edges("captions", lambda s: "media" if s["visual"] else "search")
    g.add_conditional_edges("media", lambda s: "vision" if s["cues"] or (prepared and not prepared["has_audio"]) else "audio")
    g.add_edge("audio", "vision")
    g.add_edge("vision", "search")
    g.add_edge("search", "report")
    g.add_edge("report", END)
    try:
        return g.compile().invoke(graph_input)["report"]
    except Exception as exc:
        report.update(
            status="partial" if report["scope"] != "none" else "failed",
            failed_stage=stage,
            error=type(exc).__name__,
        )
        return report


def execute_batch(plan, cleaned, external_api_consent, sources):
    """사전 검증을 마친 요청만 순차 실행한다."""
    ids = plan["ids"]
    visual = plan["visual"]
    results = []
    for i, key in enumerate(ids):
        kind = plan["kinds"][i]
        if i and kind != "upload":
            pause()
        root = store_root() / key
        try:
            root.mkdir(parents=True, exist_ok=True, mode=0o700)
            context = nullcontext() if kind == "youtube" else prepare_media(sources[key])
            with FileLock(str(root / "job.lock"), timeout=30), context as prepared:
                results.append(
                    one(
                        {
                            "video_id": key,
                            "visual": visual or prepared is not None,
                            "cues": [],
                            "external_api_consent": external_api_consent,
                            "queries": cleaned.get(key, []),
                        },
                        root, prepared, kind,
                    )
                )
        except Exception as exc:
            results.append(
                {
                    "video_id": key,
                    "status": "failed",
                    "failed_stage": "media" if kind != "youtube" else "checkpoint",
                    "error": type(exc).__name__,
                }
            )
    return {**plan, "results": results}
