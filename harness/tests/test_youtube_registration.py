"""영상 도구 노출 경계와 외부 통신 없는 기본 동작을 검증한다."""
import asyncio
import json

import pytest
from harness.mcp import sps_harness_server as server
from harness.mcp.tool_registry import PROFILE_TOOL_SPECS

NAME = "analyze_youtube_batch"
URL = "https://youtu.be/jNQXAC9IVRw"


def test_profile_boundary():
    # 분리된 Dev/DB에는 도구를 추가하지 않는다.
    for profile, specs in PROFILE_TOOL_SPECS.items():
        assert [key for key, _ in specs].count(NAME) == int(profile in ("ops", "all"))


def test_real_servers_and_dry_run():
    async def verify():
        for instance in (server.mcp, server.ops_mcp):
            tools = await instance.list_tools()
            assert [tool.name for tool in tools].count(NAME) == 1
            reply = await instance.call_tool(NAME, {"urls": [
                URL, "https://youtube.com/shorts/jNQXAC9IVRw"]})
            content = reply[0] if isinstance(reply, tuple) else reply
            plan = json.loads(content[0].text)
            assert plan["dry_run"] is True
            assert plan["ids"] == ["jNQXAC9IVRw"]
            assert plan["duplicates"] == 1
    asyncio.run(verify())


def test_invalid_input_and_consent():
    from haness.video_agent.request import batch
    with pytest.raises(ValueError):
        batch(["https://example.org/invalid"])
    with pytest.raises(PermissionError):
        batch([URL], visual=True, dry_run=False)


def test_audio_registration_and_dry_run():
    """음성 도구는 운영 및 통합 MCP에만 노출되고 기본값은 계획이다."""
    async def verify():
        for profile, specs in PROFILE_TOOL_SPECS.items():
            assert [key for key, _ in specs].count("analyze_audio") == int(profile in ("ops", "all"))
        for instance in (server.mcp, server.ops_mcp):
            reply = await instance.call_tool("analyze_audio", {"urls": ["uploads/test.wav", "uploads/test.wav"]})
            content = reply[0] if isinstance(reply, tuple) else reply
            plan = json.loads(content[0].text)
            assert plan["dry_run"] is True
            assert plan["duplicates"] == 1
    asyncio.run(verify())


def test_audio_input_and_consent():
    from haness.video_agent.request import analyze_audio, identify
    for value in ("uploads/../test.wav", "https://127.0.0.1/test.wav", "uploads/test.txt"):
        with pytest.raises(ValueError):
            analyze_audio([value])
    with pytest.raises(ValueError):
        identify("uploads/test.wav")  # 기존 영상 도구의 범위 유지
    with pytest.raises(PermissionError):
        analyze_audio(["uploads/test.wav"], dry_run=False, media_authorized=True)
    with pytest.raises(TypeError):
        analyze_audio(["uploads/test.wav"], dry_run="false")


def test_audio_transcription_no_audio_and_failure(monkeypatch):
    """외부 API 없이 실제 요청 분기와 무음/장애 처리를 검증한다."""
    from contextlib import contextmanager
    from haness.video_agent import audio, source
    from haness.video_agent.request import analyze_audio
    calls = []

    @contextmanager
    def media(value, *, allow_audio=False):
        assert allow_audio
        yield {"video_path": value, "has_audio": "silent" not in value}

    def transcribe(state):
        assert state["external_api_consent"] is True
        calls.append(state["video_path"])
        if "bad" in state["video_path"]:
            raise RuntimeError("mock failure")
        return {"transcript": "한국어 음성"}

    monkeypatch.setattr(source, "prepare_media", media)
    monkeypatch.setattr(audio, "analyze_audio", transcribe)
    result = analyze_audio(
        ["uploads/test.wav", "uploads/silent.mp4", "uploads/bad.mp3"],
        dry_run=False, media_authorized=True, external_api_consent=True,
    )
    assert [item["status"] for item in result["results"]] == ["completed", "no_audio", "failed"]
    assert result["results"][0]["transcript"] == "한국어 음성"
    assert calls == ["uploads/test.wav", "uploads/bad.mp3"]


def test_audio_only_stream_probe(monkeypatch):
    from types import SimpleNamespace
    from haness.video_agent import source
    monkeypatch.setattr(source.subprocess, "run", lambda *a, **kw:
        SimpleNamespace(stdout=json.dumps({"streams": [{"codec_type": "audio"}]})))
    assert source.probe_video("test.wav", allow_audio=True) is True
    with pytest.raises(ValueError):
        source.probe_video("test.wav")
