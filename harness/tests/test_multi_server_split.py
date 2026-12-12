# =============================================================================
# File Name   : harness/tests/test_multi_server_split.py
# Purpose     : 58개 도구의 3분할(sps-dev 29 / sps-db 26 / sps-ops 3) 및 경로 라우팅·lifespan 회귀 검증
# =============================================================================

from __future__ import annotations

import asyncio

import httpx

from harness.mcp import sps_harness_server
from harness.mcp.scope_guard import ADMIN_TOOL_NAMES
from harness.mcp.source_audit import SOURCE_AUDIT_TASK_TYPES
from harness.mcp.sps_harness_server import (
    OAUTH_SETTINGS,
    PROFILE_SERVERS,
    _CombinedMcpHttpApp,
    app,
    db_mcp,
    dev_mcp,
    mcp,
    ops_mcp,
)


def _tool_names(server) -> set[str]:
    return {tool.name for tool in server._tool_manager.list_tools()}


def test_split_server_counts_disjointness_and_exact_union() -> None:
    dev_names = _tool_names(dev_mcp)
    db_names = _tool_names(db_mcp)
    ops_names = _tool_names(ops_mcp)
    all_names = _tool_names(mcp)

    assert len(dev_names) == 29
    assert len(db_names) == 26
    assert len(ops_names) == 3
    assert len(all_names) == 58

    assert dev_names.isdisjoint(db_names)
    assert db_names.isdisjoint(ops_names)
    assert dev_names.isdisjoint(ops_names)
    assert (dev_names | db_names | ops_names) == all_names


def test_split_server_security_and_audit_wrappers_preserved() -> None:
    split_tools = {}
    for server in PROFILE_SERVERS.values():
        for tool in server._tool_manager.list_tools():
            split_tools[tool.name] = tool

    for name in ADMIN_TOOL_NAMES:
        assert getattr(split_tools[name].fn, "_sps_admin_scope_wrapped", False) is True

    for name in SOURCE_AUDIT_TASK_TYPES:
        assert getattr(split_tools[name].fn, "_sps_source_audit_wrapped", False) is True


def test_combined_http_app_routes_each_profile_path_independently() -> None:
    class _CaptureApp:
        def __init__(self, label: str) -> None:
            self.label = label
            self.paths: list[str] = []

        async def __call__(self, scope, receive, send) -> None:
            self.paths.append(scope["path"])

    class _FakeServer:
        def __init__(self, label: str) -> None:
            self.streamable = _CaptureApp(label)
            self.sse = _CaptureApp(f"{label}-sse")

        def streamable_http_app(self):
            return self.streamable

        def sse_app(self):
            return self.sse

    root = _FakeServer("all")
    dev = _FakeServer("dev")
    db = _FakeServer("db")
    ops = _FakeServer("ops")

    combined = _CombinedMcpHttpApp(
        root,
        profile_servers={"dev": dev, "db": db, "ops": ops},
    )

    async def scenario() -> None:
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(_message):
            return None

        for path in (
            "/mcp",
            "/mcp/dev",
            "/mcp/db",
            "/mcp/ops",
            "/.well-known/oauth-protected-resource/mcp/dev",
            "/.well-known/oauth-protected-resource/mcp/db",
            "/.well-known/oauth-protected-resource/mcp/ops",
            "/.well-known/openid-configuration",
        ):
            await combined({"type": "http", "method": "GET", "path": path, "headers": []}, receive, send)

    asyncio.run(scenario())

    assert dev.streamable.paths == ["/mcp/dev", "/.well-known/oauth-protected-resource/mcp/dev"]
    assert db.streamable.paths == ["/mcp/db", "/.well-known/oauth-protected-resource/mcp/db"]
    assert ops.streamable.paths == ["/mcp/ops", "/.well-known/oauth-protected-resource/mcp/ops"]
    assert root.streamable.paths == ["/mcp", "/.well-known/openid-configuration"]


def test_protected_resource_metadata_routes_return_profile_specific_resource_url() -> None:
    async def scenario() -> None:
        transport = httpx.ASGITransport(app=app)
        issuer = OAUTH_SETTINGS.issuer_url.rstrip("/")
        async with httpx.AsyncClient(transport=transport, base_url=issuer) as client:
            for profile in ("dev", "db", "ops"):
                resp = await client.get(f"/.well-known/oauth-protected-resource/mcp/{profile}")
                assert resp.status_code == 200
                body = resp.json()
                assert body["resource"] == f"{issuer}/mcp/{profile}"

    asyncio.run(scenario())


def test_combined_lifespan_starts_and_stops_all_four_mcp_apps() -> None:
    async def scenario() -> None:
        events = iter([{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}])
        sent: list[dict] = []

        async def receive():
            return next(events)

        async def send(message):
            sent.append(message)

        await app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send)
        assert [m["type"] for m in sent] == [
            "lifespan.startup.complete",
            "lifespan.shutdown.complete",
        ]

    asyncio.run(scenario())
