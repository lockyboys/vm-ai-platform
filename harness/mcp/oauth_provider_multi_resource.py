# 목적: 프로파일별 OAuth resource 파라미터를 인가 코드, JWT aud, AccessToken.resource, 리프레시 토큰 회전에 일관되게 반영한다.
# 이유: /mcp 및 /mcp/{dev,db,ops} 커넥터가 발급받은 토큰이 올바른 audience(aud)를 유지한 채 검증·갱신되도록 하기 위함이다.
# 주의점: 원본 harness/mcp/oauth_provider.py를 직접 덮어쓰지 않는 확장 모듈이며,
#       외부/미허용 resource는 allowed_oauth_resources() 기준으로 차단된다.
from __future__ import annotations

import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    OAuthClientInformationFull,
    OAuthToken,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)

from harness.mcp.oauth_provider import (
    HarnessOAuthProvider,
    HarnessOAuthSettings,
    MCP_PROFILE_PATHS,
    PendingGoogleLogin,
    allowed_oauth_resources,
)


def resolve_authorized_resource(
    requested_resource: str | None,
    settings: HarnessOAuthSettings,
) -> str:
    """인가 요청의 resource를 정규화하고 허용 리소스 목록 기준으로 반환한다.

    입력:
        requested_resource: 클라이언트가 전달한 resource URL 또는 None.
        settings: issuer_url, resource_url 등 OAuth 설정 객체.
    반환:
        끝 슬래시가 제거된 유효 MCP 리소스 URL 문자열.
    예외:
        ValueError: 허용 리소스 목록(allowed_oauth_resources)에 없는 리소스가 전달된 경우.
    """
    allowed = allowed_oauth_resources(settings.resource_url)
    default_resource = settings.resource_url.rstrip("/")
    if not requested_resource or not requested_resource.strip():
        return default_resource
    normalized = requested_resource.strip().rstrip("/")
    if normalized not in allowed:
        raise ValueError(f"Disallowed OAuth resource: {normalized}")
    return normalized


def extract_code_from_redirect_url(redirect_url: str) -> str:
    """리다이렉트 URL 쿼리에서 인가 코드(`code`)를 추출한다.

    입력:
        redirect_url: 인가 코드가 쿼리 파라미터로 포함된 리다이렉트 URL.
    반환:
        첫 번째 `code` 문자열.
    예외:
        KeyError / IndexError: 쿼리에 `code`가 없는 경우.
    """
    return parse_qs(urlparse(redirect_url).query)["code"][0]


class ProfileAudOAuthProvider(HarnessOAuthProvider):
    """프로파일별 aud 클레임을 발급·검증·리프레시 회전 전반에 보존하는 OAuth 제공자."""

    async def complete_google_authorization(
        self,
        *,
        state: str,
        google_code: str,
    ) -> str:
        """Google 인증 완료 후 pending 요청의 프로파일 resource를 AuthorizationCode에 저장한다.

        입력:
            state: 로그인 상태 식별자.
            google_code: Google OAuth 인가 코드.
        반환:
            인가 코드와 state가 포함된 MCP 클라이언트 리다이렉트 URI.
        예외:
            ValueError / PermissionError: state 만료, nonce 불일치, 미인증/미허용 이메일 또는 잘못된 resource 시 발생.
        """
        async with self._lock:
            pending = self._pending_google_logins.pop(state, None)
        if pending is None or pending.expires_at <= int(time.time()):
            raise ValueError("Google OAuth state is invalid or expired.")

        claims = await self._exchange_and_verify_google_code(google_code)
        if claims.get("nonce") != pending.nonce:
            raise ValueError("Google ID token nonce does not match the login request.")
        email = str(claims.get("email") or "").strip().lower()
        if claims.get("email_verified") is not True:
            raise PermissionError("Google account email is not verified.")
        if email not in self.settings.allowed_emails:
            raise PermissionError("Google account is not allowed to access SPS Harness MCP.")

        params = pending.params
        # 주의: params.resource가 비어 있으면 루트 resource_url로 대체하고, 값이 있으면 허용 목록을 검증한다.
        bound_resource = resolve_authorized_resource(params.resource, self.settings)

        authorization_code_value = secrets.token_urlsafe(32)
        authorization_code = AuthorizationCode(
            code=authorization_code_value,
            scopes=list(
                dict.fromkeys(
                    [
                        *(params.scopes or self.settings.default_scopes),
                        *((self.settings.admin_scope,) if self.settings.default_grants_admin else ()),
                    ]
                )
            ),
            expires_at=time.time() + self.settings.authorization_code_expire_seconds,
            client_id=pending.client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=bound_resource,
            subject=email,
        )
        async with self._lock:
            self._authorization_codes[authorization_code_value] = authorization_code
        with self._locked_authorization_code_store() as authorization_codes:
            authorization_codes[authorization_code_value] = authorization_code.model_dump(mode="json")

        return construct_redirect_uri(
            str(params.redirect_uri),
            code=authorization_code_value,
            state=params.state,
        )

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        """인가 코드를 소비하고 저장된 프로파일 resource(aud)가 바인딩된 토큰 쌍을 발급한다.

        입력:
            client: 토큰을 요청한 OAuth 클라이언트 정보.
            authorization_code: 검증 대상 AuthorizationCode 객체.
        반환:
            access_token과 refresh_token이 포함된 OAuthToken.
        예외:
            TokenError: 인가 코드가 없거나 만료·클라이언트 불일치·리소스 불일치인 경우 invalid_grant 발생.
        """
        with self._locked_authorization_code_store() as authorization_codes:
            stored_payload = authorization_codes.pop(authorization_code.code, None)
        try:
            stored = (
                AuthorizationCode.model_validate(stored_payload)
                if isinstance(stored_payload, dict)
                else None
            )
        except ValueError:
            stored = None

        if (
            stored is None
            or stored.expires_at <= time.time()
            or stored.client_id != client.client_id
            or not stored.subject
        ):
            raise TokenError("invalid_grant", "Authorization code is invalid or expired.")

        try:
            # 주의: 저장된 인가 코드의 resource를 최우선으로 사용해 다른 프로파일 토큰과 혼동을 막는다.
            token_resource = resolve_authorized_resource(
                stored.resource or authorization_code.resource,
                self.settings,
            )
        except ValueError as error:
            raise TokenError("invalid_grant", "Authorization code resource is invalid.") from error

        return self._issue_token_pair_with_resource(
            subject=stored.subject,
            client_id=stored.client_id,
            scopes=stored.scopes,
            resource=token_resource,
        )

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        """리프레시 토큰을 회전하면서 기존 토큰의 aud(프로파일 리소스)를 새 토큰에도 유지한다.

        입력:
            client: 리프레시 요청 클라이언트.
            refresh_token: 검증된 RefreshToken 객체.
            scopes: 요청된 scope 목록(비어 있으면 기존 refresh_token.scopes 사용).
        반환:
            새로 발급된 OAuthToken.
        예외:
            TokenError: 요청 scope가 기존 범위를 초과하면 invalid_scope 발생.
        """
        requested_scopes = scopes or refresh_token.scopes
        if not set(requested_scopes).issubset(refresh_token.scopes):
            raise TokenError("invalid_scope", "Requested scope exceeds the refresh token scope.")

        claims = self._decode_jwt(refresh_token.token, expected_token_use="refresh")
        raw_aud = claims.get("aud") if isinstance(claims, dict) else None
        # 주의: 리프레시 토큰의 aud가 루트 resource_url이 아닌 프로파일(/mcp/dev 등)이어도 반드시 보존한다.
        token_resource = resolve_authorized_resource(
            str(raw_aud) if isinstance(raw_aud, str) else self.settings.resource_url,
            self.settings,
        )

        await self.revoke_token(refresh_token)
        return self._issue_token_pair_with_resource(
            subject=str(refresh_token.subject),
            client_id=str(client.client_id),
            scopes=requested_scopes,
            resource=token_resource,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        """액세스 JWT를 검증하고 검증된 aud 값을 AccessToken.resource에 반영한다.

        입력:
            token: Bearer 액세스 토큰 문자열.
        반환:
            유효하면 AccessToken, 아니면 None(또는 CommonAuth 폴백 결과).
        예외:
            없음(검증 실패 시 None 반환).
        """
        claims = self._decode_jwt(token, expected_token_use="access")
        if claims is None:
            return self._load_common_auth_access_token(token)
        scopes = self._claim_scopes(claims)
        if not set(self.settings.scopes).issubset(scopes):
            return None

        aud_value = claims.get("aud")
        if not isinstance(aud_value, str) or aud_value.rstrip("/") not in allowed_oauth_resources(
            self.settings.resource_url
        ):
            return None

        normalized_aud = aud_value.rstrip("/")
        return AccessToken(
            token=token,
            client_id=str(claims["client_id"]),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            resource=normalized_aud,
            subject=str(claims["sub"]),
            claims={
                "iss": claims["iss"],
                "aud": normalized_aud,
                "jti": claims["jti"],
                "token_use": claims["token_use"],
            },
        )

    def _issue_token_pair_with_resource(
        self,
        *,
        subject: str,
        client_id: str,
        scopes: list[str],
        resource: str,
    ) -> OAuthToken:
        """지정된 프로파일 resource(aud)를 access/refresh JWT 양쪽에 바인딩해 발급한다."""
        now = int(time.time())
        bound_resource = resolve_authorized_resource(resource, self.settings)
        access_token = self._encode_jwt_with_resource(
            subject=subject,
            client_id=client_id,
            scopes=scopes,
            token_use="access",
            issued_at=now,
            expires_at=now + self.settings.access_token_expire_seconds,
            resource=bound_resource,
        )
        refresh_token = self._encode_jwt_with_resource(
            subject=subject,
            client_id=client_id,
            scopes=scopes,
            token_use="refresh",
            issued_at=now,
            expires_at=now + self.settings.refresh_token_expire_seconds,
            resource=bound_resource,
        )
        return OAuthToken(
            access_token=access_token,
            token_type="Bearer",
            expires_in=self.settings.access_token_expire_seconds,
            scope=" ".join(scopes),
            refresh_token=refresh_token,
        )

    def _encode_jwt_with_resource(
        self,
        *,
        subject: str,
        client_id: str,
        scopes: list[str],
        token_use: str,
        issued_at: int,
        expires_at: int,
        resource: str,
    ) -> str:
        """aud 클레임을 프로파일 리소스로 설정해 JWT를 서명·발급한다."""
        return self._auth.issue_token(
            subject,
            token_type=f"mcp_${token_use}",
            expires_in=expires_at - issued_at,
            issued_at=issued_at,
            additional_claims={
                "iss": self.settings.issuer_url,
                "aud": resource,
                "client_id": client_id,
                "scope": " ".join(scopes),
                "token_use": token_use,
                "nbf": issued_at,
            },
        )

    def _decode_jwt(
        self,
        token: str,
        *,
        expected_token_use: str,
        allow_revoked: bool = False,
    ) -> dict[str, Any] | None:
        """JWT 서명과 클레임을 검증하되 aud는 allowed_oauth_resources 집합 내 값으로 허용한다."""
        try:
            claims = self._auth.verify_token(
                token,
                expected_type=f"mcp_${expected_token_use}",
                leeway_seconds=30,
            )
        except Exception:
            return None

        required_claims = {
            "iss",
            "aud",
            "sub",
            "client_id",
            "scope",
            "token_use",
            "iat",
            "nbf",
            "exp",
            "jti",
        }
        aud_value = claims.get("aud")
        allowed_set = allowed_oauth_resources(self.settings.resource_url)
        if (
            not required_claims.issubset(claims)
            or claims.get("iss") != self.settings.issuer_url
            or not isinstance(aud_value, str)
            or aud_value.rstrip("/") not in allowed_set
            or claims.get("token_use") != expected_token_use
            or not isinstance(claims.get("client_id"), str)
            or not isinstance(claims.get("scope"), str)
            or not isinstance(claims.get("jti"), str)
        ):
            return None

        if not allow_revoked and str(claims["jti"]) in self._revoked_jti:
            return None
        return claims


__all__ = [
    "MCP_PROFILE_PATHS",
    "PendingGoogleLogin",
    "ProfileAudOAuthProvider",
    "allowed_oauth_resources",
    "extract_code_from_redirect_url",
    "resolve_authorized_resource",
]
