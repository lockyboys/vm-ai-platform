# 목적: 프로파일(/mcp/dev, /mcp/db, /mcp/ops)별 resource -> JWT aud -> AccessToken.resource 전파와
#       리프레시 토큰 회전 시 aud 유지 및 미허용 리소스 거부를 검증한다.
# 이유: 현재 도메인(ngrok-free.dev) 기준으로 프로파일 커넥터 인가·갱신·검증이 분리 동작하는지 확인하기 위함이다.
# 주의점: 외부 네트워크나 실제 Google OAuth 서버 호출 없이 모의 verifier와 로컬 임시 파일 레지스트리만 사용한다.
from __future__ import annotations

import asyncio
import time
from dataclasses import replace

import pytest
from mcp.server.auth.provider import AuthorizationParams, RefreshToken

from harness.mcp.oauth_provider import MCP_PROFILE_PATHS, PendingGoogleLogin, pkce_s256
from harness.mcp.oauth_provider_multi_resource import (
    ProfileAudOAuthProvider,
    extract_code_from_redirect_url,
    resolve_authorized_resource,
)
from harness.tests.test_oauth_provider import make_client, make_settings


async def _fake_verifier(_id_token: str, _client_id: str) -> dict[str, object]:
    """테스트용 Google ID 토큰 클레임 검증기."""
    return {
        "email": "allowed@example.test",
        "email_verified": True,
        "nonce": "test-nonce-value",
    }


def _build_provider(tmp_path):
    """현재 도메인 기반 테스트 설정과 ProfileAudOAuthProvider를 생성한다."""
    base = make_settings()
    settings = replace(
        base,
        issuer_url="https://subprime-glowworm-mundane.ngrok-free.dev",
        resource_url="https://subprime-glowworm-mundane.ngrok-free.dev/mcp",
        google_redirect_uri="https://subprime-glowworm-mundane.ngrok-free.dev/oauth/google/callback",
        client_registry_path=str(tmp_path / "clients.json"),
    )
    provider = ProfileAudOAuthProvider(settings, google_claims_verifier=_fake_verifier)
    return settings, provider


@pytest.mark.parametrize("profile", MCP_PROFILE_PATHS)
def test_profile_resource_binds_aud_and_survives_refresh_rotation(tmp_path, profile: str) -> None:
    """프로파일별 resource가 인가 코드 -> access/refresh JWT aud -> AccessToken.resource 및 refresh 회전에 유지된다."""
    async def scenario() -> None:
        settings, provider = _build_provider(tmp_path)
        client = make_client()
        await provider.register_client(client)

        profile_resource = f"{settings.resource_url}/{profile}"
        verifier = "test-pkce-verifier-string-123456"
        params = AuthorizationParams(
            state="mcp-state-1",
            scopes=["mcp:tools"],
            code_challenge=pkce_s256(verifier),
            redirect_uri="https://example.test/callback",
            redirect_uri_provided_explicitly=True,
            resource=profile_resource,
        )

        provider._pending_google_logins["google-state-1"] = PendingGoogleLogin(
            client_id=client.client_id,
            params=params,
            nonce="test-nonce-value",
            expires_at=int(time.time()) + 300,
        )
        redirect_url = await provider.complete_google_authorization(
            state="google-state-1",
            google_code="mock-google-code",
        )
        issued_code = extract_code_from_redirect_url(redirect_url)
        auth_code = await provider.load_authorization_code(client, issued_code)
        assert auth_code is not None
        assert auth_code.resource == profile_resource

        token_pair = await provider.exchange_authorization_code(client, auth_code)
        access = await provider.load_access_token(token_pair.access_token)
        assert access is not None
        assert access.resource == profile_resource
        assert access.claims["aud"] == profile_resource

        assert token_pair.refresh_token is not None
        refresh_claims = provider._decode_jwt(token_pair.refresh_token, expected_token_use="refresh")
        assert refresh_claims is not None
        assert refresh_claims["aud"] == profile_resource

        refresh_obj = RefreshToken(
            token=token_pair.refresh_token,
            client_id=client.client_id,
            scopes=list(refresh_claims["scope"].split()),
            expires_at=int(refresh_claims["exp"]),
            subject=str(refresh_claims["sub"]),
        )
        rotated = await provider.exchange_refresh_token(client, refresh_obj, scopes=[])
        rotated_access = await provider.load_access_token(rotated.access_token)
        assert rotated_access is not None
        assert rotated_access.resource == profile_resource
        assert rotated_access.claims["aud"] == profile_resource

    asyncio.run(scenario())


def test_disallowed_profile_resource_is_rejected(tmp_path) -> None:
    """허용되지 않은 프로파일(/mcp/admin)은 resolve_authorized_resource 단계에서 거부된다."""
    settings, _ = _build_provider(tmp_path)
    with pytest.raises(ValueError):
        resolve_authorized_resource(
            "https://subprime-glowworm-mundane.ngrok-free.dev/mcp/admin",
            settings,
        )
