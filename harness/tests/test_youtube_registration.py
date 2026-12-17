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
