"""각 영상에 독립적으로 할당하는 LangGraph 상태."""

from typing import TypedDict


class VideoState(TypedDict, total=False):
    video_id: str
    visual: bool
    external_api_consent: bool
    queries: list[str]
    cues: list[dict]
    video_path: str
    video_hash: str
    transcript: str
    vision_result: str
    evidence: list[dict]
    report: dict
