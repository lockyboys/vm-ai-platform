# ================================================================
# 파일명: audio.py
# 목적: 영상에서 음성을 추출하고 Whisper로 분석한다.
# 의존성: FFmpeg, OpenAI SDK
# ================================================================

import subprocess
import tempfile

from pathlib import Path
from .collector import input_flags

from .settings import get_settings


def analyze_audio(state: dict) -> dict:
    """
    영상의 음성을 텍스트로 변환한다.

    입력:
        검증된 영상 경로 및 외부 API 전송 동의.

    반환:
        transcript 필드에 음성 분석 결과 저장.

    주의:
        임시 음성 파일은 작업 종료 후 자동 삭제한다.
    """

    if not state.get("external_api_consent"):
        raise PermissionError("외부 API 전송 동의가 필요합니다.")

    settings = get_settings()

    with tempfile.TemporaryDirectory() as temp_dir:

        audio_path = Path(temp_dir) / "audio.mp3"

        # shell=False 방식으로 명령어 삽입 위험을 줄인다.
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel", "error",
                *input_flags(state["video_path"], allow_audio=True),
                "-i", state["video_path"],
                "-vn",
                "-ac", "1",
                "-ar", "16000",
                "-b:a", "64k",
                str(audio_path),
            ],
            check=True,
            timeout=settings["timeout_seconds"],
        )

        if audio_path.stat().st_size > 25 * 1024 * 1024:
            raise ValueError("음성 API 파일 크기 제한 초과")

        # OpenAI SDK가 기존 환경변수의 API KEY를 사용한다.
        from openai import OpenAI
        with OpenAI(timeout=120, max_retries=1) as client:
            with audio_path.open("rb") as audio_file:
                result = client.audio.transcriptions.create(
                    model=settings["audio_model"],
                    file=audio_file,
                )

        return {"transcript": result.text}
