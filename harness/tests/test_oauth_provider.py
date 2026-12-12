# =============================================================================
# File Name   : harness/tests/test_oauth_provider.py
# Purpose     : SPS Harness MCP OAuth 2.1 인증 서버 및 JWT 검증 단위 테스트
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20260902 | Codex | OAuth 2.1 PKCE, Google 로그인, 토큰 회전·폐기 기본 테스트 작성
# 20260913 | Codex | CommonAuth 허용 주체(subject) 검증 및 보안 경계 테스트 추가
# 20261206 | LuckyBoys | 허용 사용자 로그인 시 mcp:admin scope 자동 부여 검증 및 전체 주석 보강
# =============================================================================
# 이 파일은 무엇을 하나요?
# - Google OAuth 로그인 흐름, PKCE 검증, JWT 발급·변조 탐지·리프레시 회전·폐기를 검증합니다.
# - 허용되지 않은 이메일 차단 및 CommonAuth 토큰의 엄격한 허용 목록·클레임 검증을 테스트합니다.
# 주의: 테스트 전용 임시 비밀키와 로컬 더미 URL만 사용하며 운영 비밀키는 포함하지 않습니다.
"""Unit tests for HarnessOAuthProvider, PKCE, Google OAuth flow, and CommonAuth."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

import pytest
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull

from common.auth import CommonAuth
from harness.mcp.oauth_provider import (
    HarnessOAuthProvider,
    HarnessOAuthSettings,
    pkce_s256,
)


def make_settings() -> HarnessOAuthSettings:
    """테스트용 기본 OAuth 서버 설정(HTTPS URL, 허용 이메일, 만료 시간 등)을 생성한다."""
    return HarnessOAuthSettings(
        issuer_url="https://auth.example.test",
        resource_url="https://auth.example.test/mcp",
        google_client_id="google-client",
        google_client_secret="google-secret",
        google_redirect_uri="https://auth.example.test/oauth/google/callback",
        allowed_emails=frozenset({"allowed@example.test"}),
        jwt_secret_key="test-only-secret-key-with-at-least-32-bytes",
        access_token_expire_seconds=3600,
        refresh_token_expire_seconds=7200,
        authorization_code_expire_seconds=300,
        login_state_expire_seconds=600,
        scopes=("mcp:tools",),
        client_registry_path="/tmp/sps_harness_oauth_provider_test_clients.json",
    )


def make_client() -> OAuthClientInformationFull:
    """동적 등록 테스트에 사용할 공개(public, PKCE 전용) OAuth 클라이언트 정보를 반환한다."""
    return OAuthClientInformationFull(
        client_id="public-test-client",
        redirect_uris=["http://127.0.0.1:9876/callback"],
        token_endpoint_auth_method="none",
        scope="mcp:tools",
    )


def make_authorization_params() -> AuthorizationParams:
    """클라이언트가 인가 요청 시 전달하는 PKCE 챌린지 및 요청 scope 파라미터를 생성한다."""
    return AuthorizationParams(
        state="client-state",
        scopes=["mcp:tools"],
        code_challenge=pkce_s256("a" * 64),
        redirect_uri="http://127.0.0.1:9876/callback",
        redirect_uri_provided_explicitly=True,
        resource="https://auth.example.test/mcp",
    )


def test_pkce_s256_matches_rfc_7636_example() -> None:
    """RFC 7636 공식 예제 벡터와 pkce_s256() 해시 결과가 정확히 일치하는지 검증한다."""
    verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert pkce_s256(verifier) == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_environment_settings_require_https_and_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """issuer_url이 HTTPS가 아닌 HTTP로 설정되면 환경 설정 로드 시 예외가 발생해야 한다."""
    monkeypatch.setenv("SPS_MCP_OAUTH_ISSUER_URL", "http://auth.example.test")
    monkeypatch.setenv("SPS_MCP_OAUTH_ALLOWED_EMAILS", "allowed@example.test")
    monkeypatch.setenv("SPS_AUTH_JWT_SECRET_KEY", "x" * 32)
    monkeypatch.setenv("SPS_MCP_GOOGLE_CLIENT_ID", "client")
    monkeypatch.setenv("SPS_MCP_GOOGLE_CLIENT_SECRET", "secret")
    monkeypatch.setenv("SPS_MCP_OAUTH_CLIENT_REGISTRY_PATH", "/tmp/sps_oauth_test_clients.json")

    with pytest.raises(RuntimeError, match="absolute HTTPS URL"):
        HarnessOAuthSettings.from_environment()


def test_google_login_issues_and_verifies_audience_bound_jwt() -> None:
    """허용된 Google 계정 로그인 전체 흐름(인가→코드교환→토큰검증→회전→폐기)을 검증한다."""
    async def scenario() -> None:
        # 1. OAuth 프로바이더 초기화 및 클라이언트 사전 등록
        settings = make_settings()
        provider = HarnessOAuthProvider(settings)
        client = make_client()
        await provider.register_client(client)

        # 2. 인가 시작: Google OAuth 리다이렉트 URL과 state/scope 파라미터 검증
        google_redirect = await provider.authorize(client, make_authorization_params())
        query = parse_qs(urlparse(google_redirect).query)
        state = query["state"][0]
        assert query["client_id"] == [settings.google_client_id]
        assert query["redirect_uri"] == [settings.google_redirect_uri]
        assert query["scope"] == ["openid email profile"]

        # 3. Google 콜백 시뮬레이션: nonce 일치 및 대소문자 혼합 이메일 정규화 확인
        nonce = provider._pending_google_logins[state].nonce

        async def verified_google_claims(_: str) -> dict[str, object]:
            return {
                "sub": "google-subject",
                "email": "Allowed@Example.Test",
                "email_verified": True,
                "nonce": nonce,
            }

        provider._exchange_and_verify_google_code = verified_google_claims  # type: ignore[method-assign]
        client_redirect = await provider.complete_google_authorization(
            state=state,
            google_code="google-authorization-code",
        )
        callback_query = parse_qs(urlparse(client_redirect).query)
        assert callback_query["state"] == ["client-state"]

        # 4. 발급된 AuthorizationCode를 Access/Refresh 토큰 쌍으로 교환
        authorization_code = await provider.load_authorization_code(
            client,
            callback_query["code"][0],
        )
        assert authorization_code is not None
        token_pair = await provider.exchange_authorization_code(client, authorization_code)

        # 5. Access 토큰 검증: subject, client_id, audience(resource), scope 확인
        access = await provider.load_access_token(token_pair.access_token)
        assert access is not None
        assert access.subject == "allowed@example.test"
        assert access.client_id == client.client_id
        assert access.resource == settings.resource_url
        # 허용된 이메일 로그인 시 default_grants_admin=True 기본값에 의해 mcp:admin scope가 자동 포함되는지 검증
        assert access.scopes == ["mcp:tools", "mcp:admin"]

        # 6. JWT 서명 1글자 변조 시 토큰 검증이 즉시 거부되는지 확인
        tampered = token_pair.access_token[:-1] + (
            "A" if token_pair.access_token[-1] != "A" else "B"
        )
        assert await provider.load_access_token(tampered) is None

        # 7. Refresh 토큰 회전(rotation) 후 기존 Refresh 토큰이 즉시 무효화되는지 확인
        refresh = await provider.load_refresh_token(client, str(token_pair.refresh_token))
        assert refresh is not None
        rotated = await provider.exchange_refresh_token(client, refresh, ["mcp:tools"])
        assert await provider.load_access_token(rotated.access_token) is not None
        assert await provider.load_refresh_token(client, str(token_pair.refresh_token)) is None

        # 8. Access 토큰 명시적 폐기(revoke) 후 재사용이 차단되는지 확인
        await provider.revoke_token(access)
        assert await provider.load_access_token(token_pair.access_token) is None

    asyncio.run(scenario())


def test_unlisted_google_account_is_denied() -> None:
    """allowed_emails 목록에 없는 Google 계정은 로그인 콜백 단계에서 PermissionError로 차단한다."""
    async def scenario() -> None:
        provider = HarnessOAuthProvider(make_settings())
        client = make_client()
        google_redirect = await provider.authorize(client, make_authorization_params())
        state = parse_qs(urlparse(google_redirect).query)["state"][0]
        nonce = provider._pending_google_logins[state].nonce

        async def unlisted_google_claims(_: str) -> dict[str, object]:
            return {
                "email": "other@example.test",
                "email_verified": True,
                "nonce": nonce,
            }

        provider._exchange_and_verify_google_code = unlisted_google_claims  # type: ignore[method-assign]
        with pytest.raises(PermissionError, match="not allowed"):
            await provider.complete_google_authorization(
                state=state,
                google_code="google-authorization-code",
            )

    asyncio.run(scenario())


def make_common_auth(settings: HarnessOAuthSettings) -> CommonAuth:
    """실제 CommonAuth 발급기를 사용하되 운영 비밀키는 사용하지 않습니다."""
    return CommonAuth(
        secret_key=settings.jwt_secret_key,
        jwt_expire_seconds=settings.access_token_expire_seconds,
        refresh_token_expire_seconds=settings.refresh_token_expire_seconds,
    )


def test_common_auth_is_disabled_unless_subject_is_explicitly_allowed() -> None:
    """common_auth_allowed_subjects에 명시적으로 등록된 사용자 ID(대소문자 정확 일치)만 허용한다."""
    settings = make_settings()
    auth = make_common_auth(settings)
    token = auth.issue_access_token("local-user")
    # 기본 설정(허용 목록 비어 있음)에서는 CommonAuth 토큰을 거부해야 한다
    assert asyncio.run(HarnessOAuthProvider(settings).load_access_token(token)) is None
    provider = HarnessOAuthProvider(
        replace(settings, common_auth_allowed_subjects=frozenset({"local-user"}))
    )
    # 허용 목록에 없는 사용자 및 대소문자가 다른 사용자 ID는 모두 거부해야 한다
    assert asyncio.run(provider.load_access_token(auth.issue_access_token("other-user"))) is None
    assert asyncio.run(provider.load_access_token(auth.issue_access_token("Local-User"))) is None


def test_common_auth_access_token_acceptance_and_revocation() -> None:
    """허용된 CommonAuth access 토큰의 클레임 매핑, 폐기(revoke), refresh 오용 차단을 검증한다."""
    async def scenario() -> None:
        settings = replace(make_settings(), common_auth_allowed_subjects=frozenset({"local-user"}))
        provider = HarnessOAuthProvider(settings)
        auth = make_common_auth(settings)
        token = auth.issue_access_token("local-user")
        access = await provider.load_access_token(token)
        assert access is not None
        assert access.subject == "local-user"
        assert access.scopes == list(settings.scopes)
        assert access.resource == settings.resource_url
        assert access.expires_at > time.time()
        assert access.claims["auth_source"] == "common_auth"
        assert "iss" not in access.claims and "aud" not in access.claims
        # 폐기한 토큰만 거부되고 새로 발급한 토큰은 정상 통과해야 한다
        await provider.revoke_token(access)
        assert await provider.load_access_token(token) is None
        assert await provider.load_access_token(auth.issue_access_token("local-user")) is not None
        assert await provider.load_refresh_token(make_client(), token) is None

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["malformed", "bad_payload", "tampered", "wrong_key", "expired", "future", "refresh"])
def test_common_auth_invalid_tokens_are_rejected(case: str) -> None:
    """형식 오류, 변조 서명, 다른 비밀키, 만료·미래 시각, refresh 토큰 오용을 모두 거부한다."""
    settings = replace(make_settings(), common_auth_allowed_subjects=frozenset({"local-user"}))
    provider = HarnessOAuthProvider(settings)
    auth = make_common_auth(settings)
    token = auth.issue_access_token("local-user")
    if case == "malformed":
        token = "x" * 24  # 사용자 오류와 같은 점(.)이 없는 단일 문자열 형태
    elif case == "bad_payload":
        token = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.W10.invalid"
    elif case == "tampered":
        segments = token.split(".")
        segments[2] = ("A" if segments[2][0] != "A" else "B") + segments[2][1:]
        token = ".".join(segments)
    elif case == "wrong_key":
        token = make_common_auth(replace(settings, jwt_secret_key="different-test-secret-key-with-32-bytes")).issue_access_token("local-user")
    elif case == "expired":
        token = auth.issue_token("local-user", token_type="access", expires_in=1, issued_at=int(time.time()) - 5)
    elif case == "future":
        token = auth.issue_token("local-user", token_type="access", expires_in=60, issued_at=int(time.time()) + 60)
    elif case == "refresh":
        token = auth.issue_refresh_token("local-user")
    assert asyncio.run(provider.load_access_token(token)) is None


@pytest.mark.parametrize("claims", [
    {"aud": "https://other.example.test/mcp"},
    {"iss": "https://other.example.test"},
    {"token_use": "refresh"},
    {"scope": "other:scope"},
    {"scope": ["mcp:tools"]},
])
def test_common_auth_rejects_conflicting_signed_claims(claims: dict[str, object]) -> None:
    """CommonAuth 토큰 내부에 외부 aud/iss/token_use/scope 클레임이 섞여 있으면 거부한다."""
    settings = replace(make_settings(), common_auth_allowed_subjects=frozenset({"local-user"}))
    token = make_common_auth(settings).issue_token(
        "local-user", token_type="access", expires_in=60, additional_claims=claims
    )
    assert asyncio.run(HarnessOAuthProvider(settings).load_access_token(token)) is None


def test_common_auth_does_not_grant_extra_token_scopes() -> None:
    """CommonAuth 토큰에 임의의 scope(admin:all 등)가 들어 있어도 설정된 기본 scope만 부여한다."""
    settings = replace(make_settings(), common_auth_allowed_subjects=frozenset({"local-user"}))
    token = make_common_auth(settings).issue_token(
        "local-user", token_type="access", expires_in=60,
        additional_claims={"aud": settings.resource_url, "iss": settings.issuer_url, "scope": "mcp:tools admin:all"},
    )
    access = asyncio.run(HarnessOAuthProvider(settings).load_access_token(token))
    assert access is not None
    assert access.scopes == ["mcp:tools"]


def test_oauth_wrong_audience_cannot_fall_back_to_common_auth() -> None:
    """다른 resource_url(audience)용으로 발급된 OAuth JWT가 CommonAuth 경로로 우회 통과하지 못하게 막는다."""
    settings = replace(make_settings(), common_auth_allowed_subjects=frozenset({"local-user"}))
    other_provider = HarnessOAuthProvider(replace(settings, resource_url="https://other.example.test/mcp"))
    token = other_provider._issue_token_pair(subject="local-user", client_id="test-client", scopes=["mcp:tools"])
    assert asyncio.run(HarnessOAuthProvider(settings).load_access_token(token.access_token)) is None


def test_common_auth_allowlist_environment_is_explicit(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    """SPS_MCP_COMMON_AUTH_ALLOWED_SUBJECTS 환경변수의 공백 정리, 중복 제거, 와일드카드(*) 차단을 검증한다."""
    monkeypatch.setenv("SPS_MCP_OAUTH_ISSUER_URL", "https://auth.example.test")
    monkeypatch.setenv("SPS_MCP_OAUTH_ALLOWED_EMAILS", "allowed@example.test")
    monkeypatch.setenv("SPS_AUTH_JWT_SECRET_KEY", "test-only-key-" * 4)
    monkeypatch.setenv("SPS_MCP_GOOGLE_CLIENT_ID", "test-client")
    monkeypatch.setenv("SPS_MCP_GOOGLE_CLIENT_SECRET", "test-secret")
    monkeypatch.setenv("SPS_MCP_OAUTH_CLIENT_REGISTRY_PATH", str(tmp_path / "clients.json"))
    monkeypatch.setenv("SPS_MCP_OAUTH_RESOURCE_URL", "https://auth.example.test/mcp")
    monkeypatch.setenv("SPS_MCP_GOOGLE_REDIRECT_URI", "https://auth.example.test/oauth/google/callback")
    monkeypatch.delenv("SPS_MCP_COMMON_AUTH_ALLOWED_SUBJECTS", raising=False)
    assert HarnessOAuthSettings.from_environment().common_auth_allowed_subjects == frozenset()
    # 쉼표로 구분된 사용자 ID 목록에서 앞뒤 공백과 빈 항목·중복을 제거하는지 검증
    monkeypatch.setenv("SPS_MCP_COMMON_AUTH_ALLOWED_SUBJECTS", " local-user , other-user,local-user,,")
    assert HarnessOAuthSettings.from_environment().common_auth_allowed_subjects == frozenset({"local-user", "other-user"})
    # 와일드카드(*) 전체 허용 설정은 보안상 RuntimeError로 차단해야 한다
    monkeypatch.setenv("SPS_MCP_COMMON_AUTH_ALLOWED_SUBJECTS", "*")
    with pytest.raises(RuntimeError, match="explicit user IDs"):
        HarnessOAuthSettings.from_environment()
