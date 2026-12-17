"""MCP 요청은 합성 응답 없이 해당 SDK 앱에 정확히 한 번 전달한다."""

from __future__ import annotations

import json

import pytest
from mcp.server.fastmcp import FastMCP

from harness.mcp.sps_harness_server import _CombinedMcpHttpApp


@pytest.fixture()
def app_and_capture():
    """더미 하위 앱을 끼운 _CombinedMcpHttpApp 과, 하위 앱이 받은 본문 목록을 돌려준다."""
    combined = _CombinedMcpHttpApp(FastMCP("discover-fallback-test"))
    received_bodies: list[bytes] = []

    async def dummy_downstream(scope, receive, send):
        """하위 MCP 앱 대역. 받은 본문을 기록하고 200을 돌려준다."""
        body = bytearray()
        while True:
            message = await receive()
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break
        received_bodies.append(bytes(body))
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"downstream-ok"})

    # 루트(/mcp)와 프로파일 경로 모두 더미로 교체해 네트워크·세션 의존을 없앤다.
    combined._streamable_app = dummy_downstream
    combined._profile_streamable_apps = {
        name: dummy_downstream for name in ("dev", "ops", "db")
    }
    return combined, received_bodies


async def _post(app, path: str, payload: dict) -> tuple[int, bytes]:
    """ASGI 앱에 JSON POST 한 건을 보내고 (상태코드, 응답본문)을 돌려준다."""
    body = json.dumps(payload).encode("utf-8")
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    chunks = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}

    status = 0
    response_body = bytearray()

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = int(message["status"])
        elif message["type"] == "http.response.body":
            response_body.extend(message.get("body", b""))

    await app(scope, receive, send)
    return status, bytes(response_body)


MCP_PATHS = ("/mcp", "/mcp/dev", "/mcp/ops", "/mcp/db")


@pytest.mark.anyio
@pytest.mark.parametrize("path", MCP_PATHS)
async def test_discovery_reaches_correct_sdk(app_and_capture, path):
    """다른 프로파일 또는 루트로 잘못 전달되면 상태 코드가 같아도 실패한다."""
    app, bodies = app_and_capture
    calls = []

    def capture(name, downstream):
        async def record(scope, receive, send):
            calls.append((name, scope["path"]))
            await downstream(scope, receive, send)

        return record

    app._streamable_app = capture("mcp", app._streamable_app)
    app._profile_streamable_apps = {
        name: capture(name, downstream)
        for name, downstream in app._profile_streamable_apps.items()
    }
    payload = {
        "jsonrpc": "2.0",
        "id": "discover-1",
        "method": "server/discover",
        "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
    }
    status, raw = await _post(app, path, payload)
    assert calls == [(path.rsplit("/", 1)[-1], path)]
    assert (status, raw) == (200, b"downstream-ok")
    assert bodies == [json.dumps(payload).encode("utf-8")]


@pytest.mark.anyio
@pytest.mark.parametrize("path", MCP_PATHS)
async def test_other_requests_pass_through_with_body_intact(app_and_capture, path):
    """server/discover 가 아닌 요청은 본문 손실 없이 하위 앱으로 그대로 가야 한다."""
    app, received_bodies = app_and_capture
    payload = {"jsonrpc": "2.0", "id": 7, "method": "tools/list", "params": {}}

    status, raw = await _post(app, path, payload)

    assert status == 200
    assert raw == b"downstream-ok"
    # 하위 앱이 받은 본문이 원본과 완전히 같아야 한다(한 바이트라도 유실되면 연결이 깨진다).
    assert len(received_bodies) == 1
    assert json.loads(received_bodies[0]) == payload


@pytest.mark.anyio
@pytest.mark.parametrize("path", MCP_PATHS)
async def test_non_json_body_passes_through_untouched(app_and_capture, path):
    """JSON이 아닌 본문도 삼키지 말고 그대로 하위 앱에 넘겨야 한다."""
    app, received_bodies = app_and_capture
    scope = {
        "type": "http",
        "method": "POST",
        "path": path,
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
    }
    chunks = [{"type": "http.request", "body": b"not-json-at-all", "more_body": False}]

    async def receive():
        return chunks.pop(0) if chunks else {"type": "http.disconnect"}

    async def send(message):  # 응답 내용은 이 테스트의 관심사가 아니다.
        return None

    await app(scope, receive, send)

    assert received_bodies == [b"not-json-at-all"]
