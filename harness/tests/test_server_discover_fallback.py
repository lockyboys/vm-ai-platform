"""MCP 2026-07-28 클라이언트의 `server/discover` 요청에 폴백 응답을 주는지 검증한다.

배경
----
MCP 2026-07-28 리비전은 `initialize` 핸드셰이크와 세션을 없애고, 서버가 반드시
구현해야 하는 `server/discover` 메서드를 추가했다. 이 서버가 쓰는 Python SDK는
1.28.1(v1 계열)이라 그 메서드를 모르고 **HTTP 400** 을 돌려준다. 그 결과
Gemini·Claude 커넥터가 신규 등록을 하지 못하고 "서비스에 등록하지 못했습니다"로 실패한다.
(2026-12-12 서버 로그에서 rpc_method="server/discover", status=400 으로 확인됨)

SDK v2 업그레이드는 범위가 크므로(harness/memory/mcp_sdk_v2_migration_impact_20261212.md),
그 전까지의 임시 조치로 `_CombinedMcpHttpApp` 이 `server/discover` 만 직접 받아
**이 서버가 실제로 말할 수 있는 구 프로토콜 버전 목록**을 돌려준다. 그러면 클라이언트가
구 리비전으로 내려와 기존 `initialize` 경로로 접속한다.

이 테스트가 지키는 것
--------------------
1. `server/discover` 요청에 200 + 규격에 맞는 `result` 를 준다.
2. `supportedVersions` 에 2026-07-28 을 **넣지 않는다**. 넣으면 거짓 광고가 되어
   이어지는 모든 요청이 깨진다. 실제로 말할 수 있는 버전만 광고해야 한다.
3. **회귀 방지(가장 중요):** `server/discover` 가 아닌 요청은 본문이 한 바이트도
   손실되지 않은 채 원래 MCP 앱으로 그대로 전달된다. 이게 깨지면 현재 살아 있는
   모든 커넥터 연결이 끊긴다.
"""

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
    combined._profile_streamable_apps = {"dev": dummy_downstream}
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


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/mcp", "/mcp/dev"])
async def test_server_discover_is_answered_with_legacy_versions(app_and_capture, path):
    """server/discover 에 200과 구 프로토콜 버전 목록을 돌려줘야 한다."""
    app, received_bodies = app_and_capture

    status, raw = await _post(
        app,
        path,
        {
            "jsonrpc": "2.0",
            "id": "discover-1",
            "method": "server/discover",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}},
        },
    )

    assert status == 200
    answer = json.loads(raw)
    assert answer["jsonrpc"] == "2.0"
    assert answer["id"] == "discover-1"

    result = answer["result"]
    # 실제로 말할 수 있는 버전만 광고한다. 2026-07-28 을 넣으면 거짓 광고가 된다.
    assert "2026-07-28" not in result["supportedVersions"]
    assert "2025-11-25" in result["supportedVersions"]
    assert isinstance(result["capabilities"], dict)
    assert "tools" in result["capabilities"]

    # 이 요청은 하위 MCP 앱으로 가면 안 된다(가면 또 400이 난다).
    assert received_bodies == []


@pytest.mark.anyio
@pytest.mark.parametrize("path", ["/mcp", "/mcp/dev"])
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
async def test_non_json_body_passes_through_untouched(app_and_capture):
    """JSON이 아닌 본문도 삼키지 말고 그대로 하위 앱에 넘겨야 한다."""
    app, received_bodies = app_and_capture
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/mcp",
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
