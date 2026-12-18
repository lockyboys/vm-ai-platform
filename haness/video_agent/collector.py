# ================================================================
# 파일명: collector.py
# 목적: 영상 파일의 경로, 확장자, 크기 및 해시 검증
# 공통 함수: normalize_required_text, file_hash
# ================================================================

from pathlib import Path

from common.common_function import (
    normalize_required_text,
    file_hash,
)

from .settings import get_settings
from .request import SUFFIXES, AUDIO_SUFFIXES

# 플레이리스트·외부 네트워크를 여는 입력 포맷은 허용하지 않는다.
INPUT_FLAGS = ["-protocol_whitelist", "file", "-format_whitelist",
               "mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,asf,flv,mpegts,mpeg,ogg,mxf,rm"]


def input_flags(path, *, allow_audio=False):
    """짧은 전송 스트림을 MPEG-PS로 오인하지 않도록 검사와 추출에 같은 형식을 쓴다."""
    if Path(path).suffix.lower() in {".ts", ".mts", ".m2ts"}:
        return [*INPUT_FLAGS, "-f", "mpegts"]
    flags = list(INPUT_FLAGS)
    if allow_audio:
        # 음성 전용 demuxer만 추가하며 네트워크·재생목록은 계속 금지한다.
        flags[-1] += ",wav,mp3,aac,flac,aiff"
    return flags


def collect_video(state: dict, *, allow_audio=False) -> dict:
    """
    입력 영상의 유효성을 검사한다.

    입력:
        video_path가 포함된 상태 객체.

    반환:
        검증된 영상 경로 및 파일 해시.

    예외:
        파일이 없거나 허용되지 않은 형식이면 중단한다.
    """

    raw_path = normalize_required_text(
        state.get("video_path"),
        "video_path",
    )

    path = Path(raw_path).resolve()

    # 서버의 지정된 업로드 폴더 내부 파일만 허용한다.
    settings = get_settings()
    upload_root = (
        Path(settings["base_dir"]) / "uploads"
    ).resolve()

    if not path.is_relative_to(upload_root):
        raise ValueError("허용되지 않은 영상 경로입니다.")

    if not path.is_file():
        raise FileNotFoundError("영상 파일이 없습니다.")

    allowed = SUFFIXES | AUDIO_SUFFIXES if allow_audio else SUFFIXES
    if path.suffix.lower() not in allowed:
        raise ValueError("지원하지 않는 영상 형식입니다.")

    size = path.stat().st_size

    if size <= 0 or size > settings["max_file_bytes"]:
        raise ValueError("영상 파일 크기 제한 위반입니다.")

    return {
        "video_path": str(path),
        "video_hash": file_hash(str(path)),
    }
