"""외부 입력은 ID로 축소한다. 승인된 영상만 전용 업로드 경로로 받는다."""

import subprocess
import sys
import tempfile
import time
from pathlib import Path
from .request import video_id
import requests
from youtube_transcript_api import YouTubeTranscriptApi
from .settings import get_settings
from .collector import collect_video


class Session(requests.Session):
    def request(self, *args, **kwargs):
        kwargs.setdefault("timeout", (8, 30))
        return super().request(*args, **kwargs)


def captions(key):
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
