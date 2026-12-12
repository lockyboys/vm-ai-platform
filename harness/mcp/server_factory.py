# =============================================================================
# File Name   : harness/mcp/server_factory.py
# Purpose     : 프로파일별(all/dev/db/ops) FastMCP 서버 인스턴스 생성 팩토리
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20261211 | Gemini | 단일 도메인·경로 분리(/mcp, /mcp/dev, /mcp/db, /mcp/ops)용 팩토리 신설
# =============================================================================

from __future__ import annotations

from dataclasses import dataclass

from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl

from harness.mcp.oauth_provider import HarnessOAuthProvider, HarnessOAuthSettings
from harness.mcp.tool_registry import ProfileName, register_profile_tools


@dataclass(frozen=True)
class ServerProfileMeta:
    profile: ProfileName
    server_name: str
    mcp_path: str
    protected_resource_metadata_path: str


SERVER_PROFILES: dict[ProfileName, ServerProfileMeta] = {
    "all": ServerProfileMeta(
        profile="all",
        server_name="SPS Harness",
        mcp_path="/mcp",
        protected_resource_metadata_path="/.well-known/oauth-protected-resource/mcp",
    ),
    "dev": ServerProfileMeta(
        profile="dev",
        server_name="SPS Harness Dev",
        mcp_path="/mcp/dev",
        protected_resource_metadata_path="/.well-known/oauth-protected-resource/mcp/dev",
    ),
    "db": ServerProfileMeta(
        profile="db",
        server_name="SPS Harness DB",
        mcp_path="/mcp/db",
        protected_resource_metadata_path="/.well-known/oauth-protected-resource/mcp/db",
    ),
    "ops": ServerProfileMeta(
        profile="ops",
        server_name="SPS Harness Ops",
        mcp_path="/mcp/ops",
        protected_resource_metadata_path="/.well-known/oauth-protected-resource/mcp/ops",
    ),
}

SPLIT_PROFILES: tuple[ProfileName, ...] = ("dev", "db", "ops")


def _resource_url_for_profile(
    oauth_settings: HarnessOAuthSettings,
    meta: ServerProfileMeta,
) -> str:
    """프로파일 경로에 맞는 OAuth Protected Resource URL을 반환한다."""
    if meta.profile == "all":
        return oauth_settings.resource_url
    issuer = oauth_settings.issuer_url.rstrip("/")
    return f"{issuer}{meta.mcp_path}"


def create_profile_server(
    profile: ProfileName,
    *,
    instructions: str,
    oauth_settings: HarnessOAuthSettings,
    oauth_provider: HarnessOAuthProvider,
    transport_security: TransportSecuritySettings,
) -> FastMCP:
    """지정된 프로파일의 FastMCP 서버를 생성하고 소속 도구를 등록한다."""
    meta = SERVER_PROFILES[profile]
    resource_url = _resource_url_for_profile(oauth_settings, meta)
    server = FastMCP(
        name=meta.server_name,
        instructions=instructions,
        streamable_http_path=meta.mcp_path,
        transport_security=transport_security,
        auth_server_provider=oauth_provider,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(oauth_settings.issuer_url),
            resource_server_url=AnyHttpUrl(resource_url),
            client_registration_options=ClientRegistrationOptions(
                enabled=True,
                # 관리자 scope(mcp:admin)도 요청 가능하게 하되, 모든 요청에 필수인 건 required_scopes뿐이다.
                valid_scopes=list(oauth_settings.grantable_scopes),
                default_scopes=list(oauth_settings.default_scopes),
            ),
            revocation_options=RevocationOptions(enabled=True),
            required_scopes=list(oauth_settings.scopes),
        ),
    )
    register_profile_tools(server, profile)
    return server
