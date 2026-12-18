"""도구 등록과 dry-run은 분석 라이브러리와 서버 설정을 읽지 않는다."""
import hashlib
import ipaddress
from pathlib import PurePosixPath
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


# 실제 컨테이너와 영상 스트림은 다운로드 후 ffprobe로 재검사한다.
SUFFIXES = set(".mp4 .mov .mkv .webm .avi .m4v .wmv .flv .ts .mts .m2ts .mpg .mpeg .3gp .ogv .vob .asf .mxf .m4s .3g2 .divx .f4v .rm .rmvb".split())
# 독립 음성 도구에서만 허용하는 안전한 오디오 컨테이너.
AUDIO_SUFFIXES = set(".wav .mp3 .m4a .aac .flac .ogg .oga .opus .wma .aif .aiff".split())


def public_ip(value):
    address = ipaddress.ip_address(value)
    if not address.is_global or address.is_multicast or address.is_unspecified:
        raise ValueError("공개 주소만 허용합니다.")
    return str(address)


def identify(value, *, allow_audio=False):
    """서명된 URL과 업로드 파일명은 응답 및 캐시 경로에 직접 노출하지 않는다."""
    if not isinstance(value, str) or not value or "\\" in value or any(ord(c) < 32 for c in value):
        raise ValueError("영상 경로 오류")
    u = urlsplit(value)
    if u.hostname in ("youtube.com", "m.youtube.com", "www.youtube.com", "youtu.be"):
        return video_id(value), "youtube"
    allowed = SUFFIXES | AUDIO_SUFFIXES if allow_audio else SUFFIXES
    if PurePosixPath(u.path).suffix.lower() not in allowed or u.fragment:
        raise ValueError("지원되는 영상 파일 또는 HTTPS 직링크가 필요합니다.")
    if value.startswith("uploads/") and ".." not in value.split("/") and not u.query:
        kind = "upload"
    elif (u.scheme == "https" and u.hostname and u.port in (443, None)
          and u.username is None and "%" not in u.netloc and " " not in value):
        try:
            ipaddress.ip_address(u.hostname)
        except ValueError:
            if "." not in u.hostname or u.hostname.rstrip(".").endswith((".local", ".localhost")):
                raise ValueError("공개 호스트만 허용합니다.")
        else:
            public_ip(u.hostname)
        kind = "https"
    else:
        raise ValueError("uploads/ 하위 경로 또는 공개 HTTPS 영상 링크가 필요합니다.")
    return kind + "-" + hashlib.sha256(value.encode()).hexdigest(), kind


def batch(
    urls: list[str],
    dry_run: bool = True,
    visual: bool = False,
    media_authorized: bool = False,
    external_api_consent: bool = False,
    queries: dict[str, list[str]] | None = None,
) -> dict:
    """YouTube·uploads/ 하위 파일·공개 HTTPS 영상 직링크를 순차 분석한다. 일반 영상은 이용 권한과 외부 전송 동의가 필요하다. 기본 dry_run은 계획만 반환한다."""
    if not isinstance(urls, list) or not urls:
        raise ValueError("urls")
    if any(
        type(v) is not bool
        for v in (dry_run, visual, media_authorized, external_api_consent)
    ):
        raise TypeError("boolean required")
    sources = {}
    kinds = {}
    for value in urls:
        key, kind = identify(value)
        sources.setdefault(key, value)
        kinds[key] = kind
    ids = list(sources)
    needs_media = visual or any(kind != "youtube" for kind in kinds.values())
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
        "kinds": list(kinds.values()),
        "duplicates": len(urls) - len(ids),
        "dry_run": dry_run,
        "visual": visual,
        "search_count": sum(map(len, cleaned.values())),
    }
    if dry_run:
        return plan
    if (
        needs_media
        and not media_authorized
        or (needs_media or plan["search_count"])
        and not external_api_consent
    ):
        raise PermissionError("영상 이용 권한 및 외부 전송 동의 확인 필요")

    # 동의와 유효성 검사를 통과한 실제 분석 요청에 한해 그래프를 불러온다.
    from .graph import execute_batch
    return execute_batch(plan, cleaned, external_api_consent, sources)


def analyze_audio(
    urls: list[str],
    dry_run: bool = True,
    media_authorized: bool = False,
    external_api_consent: bool = False,
) -> dict:
    """음성 파일·영상·YouTube의 음성을 텍스트로 변환한다. 실행에는 이용 권한과 외부 API 전송 동의가 필요하다."""
    if not isinstance(urls, list) or not urls:
        raise ValueError("urls")
    if any(type(v) is not bool for v in (dry_run, media_authorized, external_api_consent)):
        raise TypeError("boolean required")

    # 네트워크·파일 접근 이전에 전체 입력을 검증하고 중복을 제거한다.
    sources = {}
    for value in urls:
        key, kind = identify(value, allow_audio=True)
        sources.setdefault(key, (kind, value))
    plan = {
        "ids": list(sources),
        "kinds": [kind for kind, _ in sources.values()],
        "duplicates": len(urls) - len(sources),
        "dry_run": dry_run,
    }
    if dry_run:
        return plan
    if not (media_authorized and external_api_consent):
        raise PermissionError("미디어 이용 권한 및 외부 전송 동의 확인 필요")

    # 실제 실행에서만 기존 수집·FFmpeg·Whisper 모듈을 불러온다.
    from .audio import analyze_audio as transcribe
    from .source import media, prepare_media, probe_video

    def process(state):
        if not state["has_audio"]:
            return {"status": "no_audio", "transcript": ""}
        result = transcribe({**state, "external_api_consent": external_api_consent})
        return {"status": "completed", "transcript": result["transcript"]}

    results = []
    for key, (kind, value) in sources.items():
        try:
            if kind == "youtube":
                state = media(key)
                state["has_audio"] = probe_video(state["video_path"])
                result = process(state)
            else:
                with prepare_media(value, allow_audio=True) as state:
                    result = process(state)
        except Exception as exc:
            # 원본 위치·서명 URL·API 응답은 노출하지 않고 항목별 실패를 기록한다.
            result = {"status": "failed", "error_type": type(exc).__name__}
        results.append({"id": key, "kind": kind, **result})
    return {**plan, "results": results}
