"""외부 입력은 ID로 축소한다. 승인된 영상만 전용 업로드 경로로 받는다."""

import subprocess
import sys
import tempfile
import time
from pathlib import Path
from contextlib import contextmanager
from http.client import HTTPSConnection
import json
import socket
from urllib.parse import urlsplit
from .request import public_ip, identify
import requests
from .settings import get_settings
from .collector import collect_video


class Session(requests.Session):
    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", (8, 30))
        return super().request(*args, **kwargs)


def captions(key):
    from youtube_transcript_api import YouTubeTranscriptApi
    # 시간 정보를 보존해 원본의 해당 구간을 다시 열 수 있게 한다.
    with Session() as client:
        data = YouTubeTranscriptApi(http_client=client).fetch(
            key, languages=["ko", "en"]
        )
        return [
            {"start": x.start, "text": x.text.strip()} for x in data if x.text.strip()
        ]


def pause():
    time.sleep(3)


def media(key):
    settings = get_settings()
    root = Path(settings["base_dir"]) / "uploads" / "youtube"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink():
        raise ValueError("symlink")
    dest = root / (key + ".mp4")
    if dest.is_symlink():
        raise ValueError("symlink")
    if not dest.exists():
        # 미완료 파일은 다음 작업에서 정상 영상으로 인식하지 않는다.
        with tempfile.TemporaryDirectory(dir=root) as work:
            file = Path(work) / "video.mp4"
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "yt_dlp",
                    "--ignore-config",
                    "--no-playlist",
                    "--socket-timeout",
                    "20",
                    "--retries",
                    "1",
                    "--compat-options",
                    "no-certifi",
                    "--max-filesize",
                    str(settings["max_file_bytes"]),
                    "-f",
                    "bv[height<=720][ext=mp4]+ba[ext=m4a]/b[ext=mp4]",
                    "--merge-output-format",
                    "mp4",
                    "-o",
                    str(file),
                    "https://www.youtube.com/watch?v=" + key,
                ],
                check=True,
                timeout=min(settings["timeout_seconds"], 3600),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            collect_video({"video_path": str(file)})
            file.rename(dest)
    return collect_video({"video_path": str(dest)})


def public_address(host):
    """모든 DNS 응답을 검증하고 실제 연결에 사용할 숫자 주소를 고정한다."""
    records = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = [public_ip(record[4][0]) for record in records]
    if not addresses:
        raise ValueError("호스트 주소 없음")
    return addresses[0]


class PublicHTTPS(HTTPSConnection):
    def connect(self):
        # 검증한 IP로만 연결하면서 TLS 인증서와 SNI는 원래 호스트를 사용한다.
        address = public_address(self.host)
        raw = socket.create_connection((address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


def download_direct(url, dest, limit, timeout):
    """인증 정보나 리디렉션을 전달하지 않고 파일 크기와 시간을 제한한다."""
    parsed = urlsplit(url)
    deadline = time.monotonic() + timeout
    conn = PublicHTTPS(parsed.hostname, timeout=min(timeout, 20))
    try:
        path = parsed.path + (("?" + parsed.query) if parsed.query else "")
        conn.request("GET", path)
        with conn.getresponse() as response:
            if response.status != 200 or int(response.getheader("Content-Length", "0")) > limit:
                raise ValueError("다운로드 거절 또는 용량 초과")
            size = 0
            with dest.open("xb") as out:
                while chunk := response.read1(65536):
                    size += len(chunk)
                    if size > limit or time.monotonic() > deadline:
                        raise ValueError("파일 크기 또는 시간 초과")
                    out.write(chunk)
    finally:
        conn.close()


def probe_video(path, *, allow_audio=False):
    """정지 표지 이미지를 제외한 영상 스트림과 음성 유무를 확인한다."""
    from .collector import input_flags
    result = subprocess.run(
        ["ffprobe", "-v", "error", *input_flags(path, allow_audio=allow_audio), "-show_entries",
         "stream=codec_type:stream_disposition=attached_pic", "-of", "json", str(path)],
        capture_output=True, check=True, timeout=30)
    streams = json.loads(result.stdout)["streams"]
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    has_video = any(s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")
                    for s in streams)
    if not has_video and not (allow_audio and has_audio):
        raise ValueError("영상 또는 지원되는 음성 스트림 없음")
    return has_audio


@contextmanager
def prepare_media(value, *, allow_audio=False):
    """외부 파일은 분석이 끝나면 삭제한다. 업로드 원본은 그대로 보존한다."""
    _, kind = identify(value, allow_audio=allow_audio)
    settings = get_settings()
    base = Path(settings["base_dir"]).resolve()
    root = base / "uploads"
    if root.is_symlink():
        raise ValueError("업로드 폴더 링크 불허")
    if kind == "https":
        root.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        if kind == "https":
            path = Path(work) / ("video" + Path(urlsplit(value).path).suffix.lower())
            download_direct(value, path, settings["max_file_bytes"], settings["timeout_seconds"])
        elif kind == "upload":
            path = base / value
        else:
            raise ValueError("일반 영상만 지원")
        video = collect_video({"video_path": str(path)}, allow_audio=allow_audio)
        video["has_audio"] = probe_video(video["video_path"], allow_audio=allow_audio)
        yield video
