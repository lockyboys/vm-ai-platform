"""분리 MCP 서버(/mcp/dev·/mcp/db·/mcp/ops)의 OAuth resource 허용 범위를 고정한다.

배경
----
MCP 클라이언트는 인가 요청에 `resource` 파라미터로 "어느 MCP 엔드포인트에 쓸 토큰인지"를
명시한다(RFC 8707 Resource Indicators). 프로파일 분리 이후 커넥터는
`resource=https://<host>/mcp/dev` 처럼 **프로파일 경로**를 보낸다.

그런데 `HarnessOAuthProvider.authorize()` 는 루트 리소스(`https://<host>/mcp`) 하나만
허용하고 있어, 프로파일 커넥터의 인가 요청을 다음과 같이 거부했다.

    HTTP 302 → location: https://claude.ai/api/mcp/auth_callback
               ?error=invalid_request
               &error_description=OAuth+resource+does+not+match+the+SPS+Harness+MCP+resource.

이 때문에 /mcp/dev·/mcp/db·/mcp/ops 커넥터가 "연결을 완료하지 못했습니다"로 끝났다.
(2026-12-12 서버 로그 및 curl 재현으로 확인)

이 테스트가 지키는 것
--------------------
1. 루트 리소스는 계속 허용한다(기존 /mcp 연결이 깨지면 안 된다).
2. dev·db·ops 프로파일 리소스를 허용한다.
3. 그 밖의 리소스는 계속 거부한다(허용 범위를 필요 이상으로 넓히지 않는다).
"""

from __future__ import annotations

import pytest

from harness.mcp.oauth_provider import MCP_PROFILE_PATHS, allowed_oauth_resources

# 운영과 같은 형태의 리소스 URL. 뒤에 슬래시가 붙어도 같게 다뤄져야 한다.
BASE_RESOURCE = "https://subprime-glowworm-mundane.ngrok-free.dev/mcp"


def test_root_resource_is_still_allowed() -> None:
    """루트(/mcp) 리소스는 기존 커넥터가 쓰므로 반드시 허용돼야 한다."""
    assert BASE_RESOURCE in allowed_oauth_resources(BASE_RESOURCE)


@pytest.mark.parametrize("profile", MCP_PROFILE_PATHS)
def test_each_profile_resource_is_allowed(profile: str) -> None:
    """dev·db·ops 프로파일 리소스가 허용 목록에 있어야 한다."""
    assert f"{BASE_RESOURCE}/{profile}" in allowed_oauth_resources(BASE_RESOURCE)


def test_trailing_slash_in_configured_resource_is_normalised() -> None:
    """설정값 끝에 슬래시가 있어도 중복 슬래시 없이 같은 목록을 만들어야 한다."""
    assert allowed_oauth_resources(BASE_RESOURCE + "/") == allowed_oauth_resources(BASE_RESOURCE)


@pytest.mark.parametrize(
    "rejected",
    [
        "https://subprime-glowworm-mundane.ngrok-free.dev/mcp/admin",  # 없는 프로파일
        "https://subprime-glowworm-mundane.ngrok-free.dev/mcp/dev/extra",  # 더 깊은 경로
        "https://evil.example.test/mcp/dev",  # 다른 호스트
        "https://subprime-glowworm-mundane.ngrok-free.dev/agent/chat",  # MCP 가 아닌 경로
    ],
)
def test_unknown_resources_are_still_rejected(rejected: str) -> None:
    """허용 범위를 필요 이상으로 넓히면 안 된다. 목록에 없는 리소스는 거부한다."""
    assert rejected not in allowed_oauth_resources(BASE_RESOURCE)


def test_profile_list_matches_the_split_server_design() -> None:
    """프로파일 목록이 서버 분리 설계(dev/db/ops 3종)와 어긋나지 않아야 한다."""
    assert MCP_PROFILE_PATHS == ("dev", "db", "ops")
