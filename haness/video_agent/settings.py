# ================================================================
# 파일명: settings.py
# 목적: 기존 루트 config.py 및 .env 설정 연동
# 의존성: config.py
# ================================================================

import os
import config


def get_settings() -> dict:
    """
    영상 분석에 필요한 설정을 반환한다.

    입력:
        없음.

    반환:
        API 모델명, 처리 제한 및 DB 역할.

    주의:
        API KEY는 반환하거나 로그에 기록하지 않는다.
    """

    return {
        "base_dir": str(config.BASE_DIR),
        "audio_model": os.getenv(
            "VIDEO_AUDIO_MODEL",
            "whisper-1",
        ),
        "vision_model": os.getenv(
            "VIDEO_VISION_MODEL",
            "gpt-4o-mini",
        ),
        "database_role": os.getenv(
            "VIDEO_DATABASE_ROLE",
            "COMMON",
        ),
        "max_frames": 8,
        "timeout_seconds": 120,
        "max_file_bytes": config.MAX_UPLOAD_SIZE_BYTES,
        "collection": "video_analysis",
    }
