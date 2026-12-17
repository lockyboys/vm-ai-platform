"""도구 등록과 dry-run은 분석 라이브러리와 서버 설정을 읽지 않는다."""
import re
from urllib.parse import parse_qs, urlsplit


def video_id(url):
    if not isinstance(url, str) or any(ord(c) <= 32 for c in url):
        raise ValueError("URL")
    u = urlsplit(url)
    host = u.netloc.lower()
    ids = parse_qs(u.query, keep_blank_values=True).get("v", [])
    key = ""
    if host == "youtu.be" and not ids:
        key = u.path[1:]
    elif host in ("youtube.com", "www.youtube.com", "m.youtube.com"):
        if u.path == "/watch" and len(ids) == 1:
            key = ids[0]
        elif not ids and u.path.startswith(("/shorts/", "/live/", "/embed/")):
            key = u.path.split("/", 2)[2]
    if u.scheme != "https" or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
        raise ValueError("유효한 YouTube 영상 링크가 필요합니다.")
    return key


def batch(
    urls: list[str],
    dry_run: bool = True,
    visual: bool = False,
    media_authorized: bool = False,
    external_api_consent: bool = False,
    queries: dict[str, list[str]] | None = None,
) -> dict:
    """유튜브 URL을 순차 분석한다. 기본은 계획만 반환한다. queries는 영상 ID별 공개 검색어다."""
    if not isinstance(urls, list) or not urls:
        raise ValueError("urls")
    if any(
        type(v) is not bool
        for v in (dry_run, visual, media_authorized, external_api_consent)
    ):
        raise TypeError("boolean required")
    ids = list(dict.fromkeys(video_id(url) for url in urls))
    if queries is None:
        queries = {}
    if not isinstance(queries, dict) or not set(queries) <= set(ids):
        raise ValueError("queries")
    cleaned = {}
    for key, qs in queries.items():
        if not isinstance(qs, list) or any(
            not isinstance(q, str) or not q.strip() for q in qs
        ):
            raise ValueError("query")
        cleaned[key] = list(dict.fromkeys(q.strip() for q in qs))
    plan = {
        "ids": ids,
        "duplicates": len(urls) - len(ids),
        "dry_run": dry_run,
        "visual": visual,
        "search_count": sum(map(len, cleaned.values())),
    }
    if dry_run:
        return plan
    if (
        visual
        and not media_authorized
        or (visual or plan["search_count"])
        and not external_api_consent
    ):
        raise PermissionError("영상 이용 권한 및 외부 전송 동의 확인 필요")

    # 동의와 유효성 검사를 통과한 실제 분석 요청에 한해 그래프를 불러온다.
    from .graph import execute_batch
    return execute_batch(plan, cleaned, external_api_consent)
