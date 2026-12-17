# =============================================================================
# File Name   : harness/mcp/sps_harness_server.py
# Purpose     : SPS Harness를 시작하고 명령어를 연결하는 중심 파일
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20260902 | Codex | Harness 표준 파일 헤더와 서버 역할 설명을 보강했음
# =============================================================================
# 이 파일은 무엇을 하나요?
# - 사용자가 Harness 명령어를 쓰면, 알맞은 도구 파일로 연결합니다.
# - 로그인 확인과 작업 이력 읽기·쓰기 창구도 여기서 준비합니다.
# 주의: 실제 업무 처리는 각 tools 파일에서 합니다. 이 파일에 업무 규칙을 중복 작성하지 않습니다.
#
# 원인	                                            해결
# 파일 경로 직접 실행으로 /data/vm_project가            프로젝트 루트에서 모듈로 실행
# import 경로에서 빠짐	
# 올바른 실행	                                      cd /data/vm_project && PYTHONPATH=/data/vm_project 
#                                                   /data/vm_project/venv/bin/python -m 
#                                                   harness.mcp.sps_harness_server
#
# 또는 현재 systemd의 ExecStart=/data/vm_project/venv/bin/python -m harness.mcp.sps_harness_server 
# 방식은 올바릅니다.
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastapi import Request, Response
from mcp.server.auth.settings import (
    AuthSettings,
    ClientRegistrationOptions,
    RevocationOptions,
)
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse, Response
from harness.mcp.server_factory import SPLIT_PROFILES, create_profile_server
from harness.mcp.oauth_provider import (
    HarnessOAuthProvider,
    HarnessOAuthSettings,
)
from harness.mcp.tools.source_tools import (
    source_read,
    source_search,
)
from harness.mcp.tools.write_tools import (
    source_write,
)
from harness.mcp.tools.patch_tools import (
    source_delete,
    source_rename,
    source_patch,
)
from harness.mcp.tools.repository_tools import (
    repository_foreign_keys,
    repository_inventory,
    repository_logical_relations,
    table_data,
    table_schema,
)
from harness.mcp.tools.mongodb_tools import (
    mongodb_collection_stats,
    mongodb_create_collection,
    mongodb_documents,
    mongodb_list_collections,
    mongodb_rename_collection,
    mongodb_save_document,
    mongodb_update_document,
    verified_sql,
)
from harness.mcp.tools.backup_tools import (
    database_backup_create,
    database_backup_verify,
    mongodb_backup_collection,
    mongodb_backup_delete,
    mongodb_backup_verify,
)
from harness.mcp.tools.verified_sql_tools import (
    verified_sql_register,
    verified_sql_execute,
)
# 20261206 | Claude | Ulixee Hero 패시브 프로브 도구 (일반 공개 URL, 결과는 파일로만 저장)
from harness.mcp.tools.crawler_probe_tools import crawler_probe
from haness.video_agent.request import batch as analyze_youtube_batch
from harness.mcp.tools.execution_link_document_tools import mongodb_repair_execution_link_ids
from harness.mcp.tools.mongodb_delete_tool import mongodb_delete_document
from harness.mcp.tools.model_history_audit_ddl_tool import mariadb_ddl_execute
from harness.mcp.tools.identifier_tools import (
    identifier_generate,
)
from harness.mcp.tools.object_lifecycle_tools import (
    object_lifecycle_reconcile,
)
from harness.mcp.tools.repository_table_object_tools import (
    repository_table_object_reconcile,
)
from harness.mcp.tools.git_tools import (
    git_diff,
    git_blame,
    git_log,
    git_status,
)
from harness.mcp.tools.git_mutation_tools import (
    git_commit,
    git_stage_manage,
)
from harness.mcp.tools.operational_tools import (
    operational_service_diagnostics,
)
from harness.mcp.tools.agent_memory_tools import (
    agent_long_term_memory_save,
)
# Source-review implementation belongs to the user-requested haness package.
from harness.mcp.tools.multi_persona_tools import review_python_source
# 2026-11-10: 어느 AI(Gemini·ChatGPT·Claude·Ollama)가 만든 수정 코드든 검증·백업·적용·되돌림으로 반영.
from harness.mcp.tools.apply_proposal_tools import apply_source_proposal
# 2026-11-11 LuckyBoys: 범용 자기 수리 엔진(등록된 대상 실행 → 판정 → 수리 → 재실행). 둘 다 dry_run 기본값 True.
from harness.mcp.agents.self_repair_engine import self_repair_run, self_repair_target_register
from harness.mcp.tools.orchestrator_tools import run_sps_orchestrator
from harness.mcp.tools.pytest_tools import (
    run_pytest_verification,
)
from harness.mcp.tools.pytest_jobs import submit as submit_pytest_job, status as pytest_job_status
from harness.mcp.tools.blind_review_jobs_v2 import submit as submit_blind_review, status as blind_review_status
from harness.mcp.tools.source_edit_guard import status as source_edit_guard_status
from harness.mcp.tools.execution_tools import (
    mcp_codex_apps_run_python_source,
)

PROJECT_ROOT = Path("/data/vm_project")
HARNESS_ROOT = PROJECT_ROOT / "harness"
MEMORY_ROOT = HARNESS_ROOT / "memory"
INSTRUCTION_FILE = (
    HARNESS_ROOT
    / "instructions"
    / "SPS_HARNESS_STANDARD.md"
)

OAUTH_SETTINGS = HarnessOAuthSettings.from_environment()
OAUTH_PROVIDER = HarnessOAuthProvider(OAUTH_SETTINGS)
LOGGER = logging.getLogger(__name__)


# Google OAuth responses must return to the callback route below; /mcp is the MCP endpoint.
GOOGLE_CALLBACK_PATH = "/oauth/google/callback"


def _google_callback_uri_matches_route(google_redirect_uri: str) -> bool:
    """Check that the configured Google redirect URI targets this callback route."""
    parsed = urlparse(google_redirect_uri)
    # Exact path matching avoids silently accepting the MCP transport path or a different callback.
    return (
        parsed.scheme == "https"
        and bool(parsed.netloc)
        and parsed.path == GOOGLE_CALLBACK_PATH
        and not parsed.query
        and not parsed.fragment
    )


def _transport_security_settings(
    settings: HarnessOAuthSettings,
) -> TransportSecuritySettings:
    """Allow only the one configured public OAuth authority at the HTTP edge."""
    issuer = urlparse(settings.issuer_url)
    public_authority = issuer.netloc
    google_callback = urlparse(settings.google_redirect_uri)
    configured_authorities = {
        urlparse(settings.resource_url).netloc,
        google_callback.netloc,
    }
    if not public_authority or configured_authorities != {public_authority}:
        raise RuntimeError(
            "SPS MCP OAuth issuer, resource, and Google callback URLs must "
            "use the same public HTTPS authority."
        )
    # Keep MCP available during configuration repair, but make an incorrect callback visible in logs.
    if not _google_callback_uri_matches_route(settings.google_redirect_uri):
        expected_callback_uri = f"{settings.issuer_url.rstrip('/')}{GOOGLE_CALLBACK_PATH}"
        LOGGER.error(
            "Google OAuth redirect URI does not match the callback route. "
            "Register and configure this exact URI: %s",
            expected_callback_uri,
        )
    # return TransportSecuritySettings(
    #     enable_dns_rebinding_protection=True,
    #     allowed_hosts=[public_authority],
    #     allowed_origins=[settings.issuer_url],
    # )
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        # Gateway 호스트와 실제 백엔드 Host만 허용해 421을 막습니다.
        allowed_hosts=[
            public_authority,
            "subprime-glowworm-mundane.ngrok-free.dev",
            # 로컬 에이전트 요청의 Host에 포트가 붙으므로 명시적으로 허용합니다.
            # 와일드카드는 루프백 주소에만 적용해 외부 Host 제한은 유지합니다.
            "127.0.0.1:*",
            "localhost:*",
            "[::1]:*",
        ],
        allowed_origins=[settings.issuer_url],
    )


mcp = FastMCP(
    name="SPS Harness",
    instructions="""
You are connected to the Story Programming Harness.

Always:
- Follow Repository First.
- Follow Generator First.
- Follow Metadata Driven.
- Treat the Repository as the Single Source of Truth.
- Do not hardcode Repository-managed values.
- Check the current checkpoint before beginning repository work.
- Inspect actual structures and stored data before declaring completion.
- Preserve decisions, migration evidence, and verification results.
""",
    transport_security=_transport_security_settings(OAUTH_SETTINGS),
    auth_server_provider=OAUTH_PROVIDER,
    auth=AuthSettings(
        issuer_url=AnyHttpUrl(OAUTH_SETTINGS.issuer_url),
        resource_server_url=AnyHttpUrl(OAUTH_SETTINGS.resource_url),
        client_registration_options=ClientRegistrationOptions(
            enabled=True,
            # 관리자 scope(mcp:admin)도 요청 가능하게 하되, 모든 요청에 필수인 건 아래 required_scopes뿐이다.
            valid_scopes=list(OAUTH_SETTINGS.grantable_scopes),
            default_scopes=list(OAUTH_SETTINGS.default_scopes),
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=list(OAUTH_SETTINGS.scopes),
    ),
)


def _openid_configuration() -> dict[str, object]:
    """Return settings-derived OAuth metadata at the OpenID Discovery alias."""

    issuer_url = OAUTH_SETTINGS.issuer_url.rstrip("/")
    return {
        "issuer": f"{issuer_url}/",
        "authorization_endpoint": f"{issuer_url}/authorize",
        "token_endpoint": f"{issuer_url}/token",
        "registration_endpoint": f"{issuer_url}/register",
        "revocation_endpoint": f"{issuer_url}/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": list(OAUTH_SETTINGS.scopes),
    }

@mcp.custom_route("/.well-known/openid-configuration", methods=["GET"])
async def openid_configuration(_: Request) -> Response:
    """Expose OAuth metadata through the OpenID Discovery compatibility path."""

    return JSONResponse(_openid_configuration())


@mcp.custom_route(GOOGLE_CALLBACK_PATH, methods=["GET"])
async def google_oauth_callback(request: Request) -> Response:
    """Complete Google OIDC and return the MCP authorization code."""

    state = request.query_params.get("state", "")
    if not state:
        return PlainTextResponse("Google OAuth state is required.", status_code=400)

    google_error = request.query_params.get("error")
    if google_error:
        try:
            redirect_uri = await OAUTH_PROVIDER.google_error_redirect(
                state=state,
                error_description="Google login was not completed.",
            )
        except ValueError:
            return PlainTextResponse("Google OAuth state is invalid or expired.", status_code=400)
        return RedirectResponse(redirect_uri, status_code=302)

    google_code = request.query_params.get("code", "")
    if not google_code:
        return PlainTextResponse("Google OAuth code is required.", status_code=400)

    try:
        redirect_uri = await OAUTH_PROVIDER.complete_google_authorization(
            state=state,
            google_code=google_code,
        )
    except PermissionError as error:
        return PlainTextResponse(str(error), status_code=403)
    except (ValueError, httpx.HTTPError) as error:
        LOGGER.warning(
            "Google OAuth verification failed: %s",
            error,
        )
        return PlainTextResponse("Google OAuth verification failed.", status_code=400)
    return RedirectResponse(redirect_uri, status_code=302)


@mcp.tool()
def get_harness_instructions() -> str:
    """Read the official SPS Harness operating standard."""

    if not INSTRUCTION_FILE.exists():
        return "SPS Harness instruction file was not found."

    return INSTRUCTION_FILE.read_text(encoding="utf-8")


def _checkpoint_directory() -> Path:
    """Return the auditable checkpoint directory."""

    return MEMORY_ROOT / "checkpoints"


def _dated_checkpoint_file(now: datetime | None = None) -> Path:
    """Use Korea Standard Time so one workday maps to one checkpoint file."""

    kst_now = now or datetime.now(ZoneInfo("Asia/Seoul"))
    return _checkpoint_directory() / f"current_{kst_now:%Y%m%d}.md"


@mcp.tool()
def get_current_checkpoint() -> str:
    """Return today's checkpoint, or the latest dated checkpoint when needed."""

    checkpoint_dir = _checkpoint_directory()
    dated_files = sorted(checkpoint_dir.glob("current_*.md")) if checkpoint_dir.exists() else []
    checkpoint_file = _dated_checkpoint_file()
    if not checkpoint_file.exists() and dated_files:
        checkpoint_file = dated_files[-1]
    # Read legacy data only until the one-time rename has been completed.
    if not checkpoint_file.exists():
        checkpoint_file = checkpoint_dir / "current.md"
    if not checkpoint_file.exists():
        return "No current checkpoint is registered."
    return checkpoint_file.read_text(encoding="utf-8")


@mcp.tool()
def update_current_checkpoint(
    checkpoint_text: str,
) -> str:
    """Write today's dated checkpoint and prepend an auditable KST write time."""

    checkpoint_file = _dated_checkpoint_file()
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    written_at = datetime.now(ZoneInfo("Asia/Seoul")).isoformat(timespec="seconds")
    # Preserve supplied history and record the time of every accepted write.
    timestamped_text = f"> Checkpoint updated at: {written_at} KST\n\n{checkpoint_text.lstrip()}"
    checkpoint_file.write_text(timestamped_text, encoding="utf-8")
    return checkpoint_file.read_text(encoding="utf-8")


@mcp.tool()
def list_harness_memory() -> str:
    """List auditable SPS Harness memory files."""

    if not MEMORY_ROOT.exists():
        return json.dumps([], ensure_ascii=False)

    files = [
        str(path.relative_to(PROJECT_ROOT))
        for path in MEMORY_ROOT.rglob("*")
        if path.is_file()
    ]

    return json.dumps(
        sorted(files),
        ensure_ascii=False,
        indent=2,
    )


@mcp.tool()
def read_harness_memory(relative_path: str) -> str:
    """Read one file from the SPS Harness memory directory."""

    requested_path = (
        MEMORY_ROOT
        / relative_path
    ).resolve()

    memory_root = MEMORY_ROOT.resolve()

    if memory_root not in requested_path.parents:
        raise ValueError(
            "The requested path is outside Harness memory."
        )

    if not requested_path.exists():
        return "Requested memory file was not found."

    if not requested_path.is_file():
        return "Requested path is not a file."

    return requested_path.read_text(encoding="utf-8")

# ==============================================================================
# /agent/chat 투명 리버스 프록시 라우터
# 목적: 게이트웨이에서 8000번으로 들어온 에이전트 대화 요청을 8012번으로 자동 전달
# 주의: Authorization 헤더(토큰)를 그대로 보존하여 전달합니다.
# ==============================================================================
# @app.api_route("/agent/chat", methods=["POST", "OPTIONS"])
# async def proxy_agent_chat(request: Request):
#     async with httpx.AsyncClient() as client:
#         body = await request.body()
#         headers = dict(request.headers)
#         headers.pop("host", None)
#         headers.pop("content-length", None)
        
#         # 로컬 8012번 LangGraph 에이전트로 토큰과 바디를 그대로 전달
#         resp = await client.request(
#             method=request.method,
#             url="http://127.0.0.1:8012/agent/chat",
#             headers=headers,
#             content=body,
#             timeout=600.0,
#         )
#         return Response(content=resp.content, status_code=resp.status_code, headers=dict(resp.headers))

# 파괴적 도구(scope_guard.ADMIN_TOOL_NAMES, 5개 — 중복 도구 3종 완전 제거 반영)는 등록 전에 관리자 scope 가드로 감싼다.
# 모드는 SPS_MCP_ADMIN_SCOPE_MODE=off|audit|enforce 이고 기본값 off라 지금 동작은 그대로다.
# (모드 변경은 환경변수 수정 후 서비스 재시작으로 반영된다. 이름이 없으면 기동 시 바로 실패해
#  가드 누락을 숨기지 않는다 — tests/test_admin_scope_guard.py가 목록과 등록부를 대조한다.)
from harness.mcp.scope_guard import ADMIN_TOOL_NAMES, admin_scope_required  # noqa: E402

for _admin_tool_name in sorted(ADMIN_TOOL_NAMES):
    globals()[_admin_tool_name] = admin_scope_required(globals()[_admin_tool_name])
del _admin_tool_name

# 소스 도구(source_audit.SOURCE_AUDIT_TASK_TYPES, 6개)는 등록 전에 감사 기록 래퍼로 감싼다.
# 호출이 정상 종료되면 harness_source_audit에 등록 Verified SQL로 1건씩 남긴다(실패해도 도구는 계속).
# tests/test_source_audit_wrapper.py가 이 감싸기가 mcp.tool() 등록보다 앞에 있는지 대조한다.
from harness.mcp.source_audit import SOURCE_AUDIT_TASK_TYPES, source_audit_recorded  # noqa: E402

for _audit_tool_name in sorted(SOURCE_AUDIT_TASK_TYPES):
    globals()[_audit_tool_name] = source_audit_recorded(globals()[_audit_tool_name])
del _audit_tool_name

mcp.tool()(source_search)
mcp.tool()(source_read)
mcp.tool()(source_write)
mcp.tool()(source_patch)
mcp.tool()(source_delete)
mcp.tool()(source_rename)
mcp.tool()(run_pytest_verification)
mcp.tool(name="submit_pytest_job")(submit_pytest_job)
mcp.tool(name="pytest_job_status")(pytest_job_status)
mcp.tool(name="submit_blind_review")(submit_blind_review)
mcp.tool(name="blind_review_status")(blind_review_status)
mcp.tool(name="source_edit_guard_status")(source_edit_guard_status)
# Reuse Multi-Persona CLI without embedding it into the general Gemini chat server.
mcp.tool()(review_python_source)
# LLM 종류와 무관하게 호출 가능한 자동 적용 도구(dry_run 기본값 True).
mcp.tool()(apply_source_proposal)
# 대상 등록(backend=config|repository)과 등록 대상 실행(백그라운드 job, job_id 로 상태 조회).
mcp.tool()(self_repair_target_register)
mcp.tool()(self_repair_run)
mcp.tool()(run_sps_orchestrator)
mcp.tool(name="mcp_codex_apps_run_python_source")(mcp_codex_apps_run_python_source)
mcp.tool()(agent_long_term_memory_save)

mcp.tool()(table_schema)
mcp.tool()(table_data)
mcp.tool()(repository_inventory)
mcp.tool()(repository_foreign_keys)
mcp.tool()(repository_logical_relations)

mcp.tool()(verified_sql)
mcp.tool()(verified_sql_register)
mcp.tool()(verified_sql_execute)
mcp.tool()(crawler_probe)
# 기본 요청은 dry-run이며 실제 분석 의존성은 실행 동의 확인 후 불러온다.
mcp.tool(name="analyze_youtube_batch")(analyze_youtube_batch)
mcp.tool()(mariadb_ddl_execute)
mcp.tool()(identifier_generate)
mcp.tool()(object_lifecycle_reconcile)
mcp.tool()(repository_table_object_reconcile)
mcp.tool()(mongodb_list_collections)
mcp.tool()(mongodb_create_collection)
mcp.tool()(mongodb_collection_stats)
mcp.tool()(mongodb_documents)
mcp.tool()(mongodb_rename_collection)
mcp.tool()(mongodb_save_document)
mcp.tool()(mongodb_update_document)
# Separate verified-link repair; existing generic update protections remain unchanged.
mcp.tool()(mongodb_repair_execution_link_ids)
mcp.tool()(mongodb_delete_document)
mcp.tool()(database_backup_create)
mcp.tool()(database_backup_verify)
mcp.tool()(mongodb_backup_collection)
mcp.tool()(mongodb_backup_verify)
mcp.tool()(mongodb_backup_delete)

mcp.tool()(git_status)
mcp.tool()(git_diff)
# Expose bounded, read-only Git history and line attribution queries.
mcp.tool()(git_log)
mcp.tool()(git_blame)
# 스테이징 조회·추가·삭제반영·해제·전체해제·선택유지 통합 도구(index만 변경, 작업 파일 불변).
mcp.tool()(git_stage_manage)
mcp.tool()(git_commit)

mcp.tool()(operational_service_diagnostics)
# Agent commands are exposed by the existing /agent/chat HTTP API only.


class _CombinedMcpHttpApp:
    """Serve Streamable HTTP and the legacy SSE session transport together."""

    def __init__(
        self,
        server: FastMCP,
        *,
        profile_servers: dict[str, FastMCP] | None = None,
    ) -> None:
        self._streamable_app = server.streamable_http_app()
        self._sse_app = server.sse_app()
        self._profile_streamable_apps = {
            name: prof_server.streamable_http_app()
            for name, prof_server in (profile_servers or {}).items()
        }

    async def _run_combined_lifespan(self, scope, receive, send) -> None:
        """루트 + 3개 프로파일 MCP 앱의 ASGI lifespan을 함께 기동·종료한다."""
        import asyncio

        apps = [self._streamable_app, *self._profile_streamable_apps.values()]
        in_queues: list[asyncio.Queue] = []
        started_events: list[asyncio.Event] = []
        stopped_events: list[asyncio.Event] = []
        tasks: list[asyncio.Task] = []

        async def _drive_child(child_app, q_in, ev_started, ev_stopped):
            async def child_receive():
                return await q_in.get()

            async def child_send(message):
                msg_type = message.get("type")
                if msg_type == "lifespan.startup.complete":
                    ev_started.set()
                elif msg_type == "lifespan.shutdown.complete":
                    ev_stopped.set()

            await child_app(scope, child_receive, child_send)

        for child_app in apps:
            q_in: asyncio.Queue = asyncio.Queue()
            ev_started = asyncio.Event()
            ev_stopped = asyncio.Event()
            in_queues.append(q_in)
            started_events.append(ev_started)
            stopped_events.append(ev_stopped)
            tasks.append(asyncio.create_task(_drive_child(child_app, q_in, ev_started, ev_stopped)))

        while True:
            message = await receive()
            msg_type = message.get("type")
            if msg_type == "lifespan.startup":
                for q_in in in_queues:
                    await q_in.put({"type": "lifespan.startup"})
                await asyncio.gather(*(ev.wait() for ev in started_events))
                await send({"type": "lifespan.startup.complete"})
            elif msg_type == "lifespan.shutdown":
                for q_in in in_queues:
                    await q_in.put({"type": "lifespan.shutdown"})
                await asyncio.gather(*(ev.wait() for ev in stopped_events))
                await asyncio.gather(*tasks, return_exceptions=True)
                await send({"type": "lifespan.shutdown.complete"})
                return

    @staticmethod
    def _safe_log_text(value: object, limit: int = 160) -> str:
        """Bound and sanitize protocol metadata so log lines cannot contain raw controls."""
        text = str(value)
        return "".join(
            character if character.isprintable() and character not in "\r\n" else "?"
            for character in text
        )[:limit]

    @classmethod
    def _request_diagnostics(
        cls,
        scope,
        body_prefix: bytes,
        body_bytes: int,
        body_hash: str,
        body_complete: bool,
        status: int,
    ) -> dict[str, object]:
        """Build safe 4xx evidence without logging authorization or JSON-RPC values."""
        headers = {
            name.decode("latin1").lower(): value.decode("latin1")
            for name, value in scope.get("headers", [])
        }
        diagnostic: dict[str, object] = {
            "request_id": uuid.uuid4().hex,
            "status": status,
            "method": cls._safe_log_text(scope.get("method", ""), 16),
            "path": cls._safe_log_text(scope.get("path", ""), 120),
            "client": cls._safe_log_text((scope.get("client") or ("unknown",))[0], 80),
            "content_type": cls._safe_log_text(headers["content-type"], 120) if "content-type" in headers else None,
            "accept": cls._safe_log_text(headers["accept"], 160) if "accept" in headers else None,
            "mcp_protocol_version": cls._safe_log_text(headers["mcp-protocol-version"], 80)
            if "mcp-protocol-version" in headers else None,
            "has_mcp_session_id": "mcp-session-id" in headers,
            "has_last_event_id": "last-event-id" in headers,
            "has_authorization": "authorization" in headers,
            "has_cookie": "cookie" in headers,
            "body_bytes": body_bytes,
            "body_complete": body_complete,
            "body_sha256": body_hash,
        }
        if body_bytes == 0 and not body_complete:
            diagnostic["body_parse"] = "not_read"
            return diagnostic
        if body_bytes > len(body_prefix):
            diagnostic["body_parse"] = "over_metadata_limit"
            return diagnostic
        if not body_complete:
            diagnostic["body_parse"] = "incomplete"
            return diagnostic
        if not body_prefix:
            diagnostic["body_parse"] = "empty"
            return diagnostic
        try:
            payload = json.loads(body_prefix.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            diagnostic["body_parse"] = "invalid_json"
            return diagnostic
        if not isinstance(payload, dict):
            diagnostic["body_parse"] = "json_non_object"
            return diagnostic

        def field_names(value: object) -> list[str]:
            if not isinstance(value, dict):
                return []
            return sorted({
                cls._safe_log_text(key, 40)
                for key in list(value)[:50]
            })

        params = payload.get("params")
        diagnostic.update({
            "body_parse": "json_object",
            "rpc_version": cls._safe_log_text(payload["jsonrpc"], 20)
            if isinstance(payload.get("jsonrpc"), str) else None,
            "rpc_method": cls._safe_log_text(payload["method"], 120)
            if isinstance(payload.get("method"), str) else None,
            "rpc_id_type": type(payload["id"]).__name__ if "id" in payload else "missing",
            "body_root_keys": field_names(payload),
            "body_params_keys": field_names(params),
        })
        return diagnostic

    async def _call_mcp_with_diagnostics(self, scope, receive, send) -> None:
        """Capture a bounded JSON prefix and hash for /mcp 4xx diagnostics only."""
        body_hash = hashlib.sha256()
        body_prefix = bytearray()
        body_bytes = 0
        body_complete = False
        metadata_limit = 65536

        async def diagnostic_receive():
            nonlocal body_bytes, body_complete
            message = await receive()
            if message.get("type") == "http.request":
                chunk = message.get("body", b"")
                body_bytes += len(chunk)
                body_hash.update(chunk)
                remaining = metadata_limit - len(body_prefix)
                if remaining > 0:
                    body_prefix.extend(chunk[:remaining])
                if not message.get("more_body", False):
                    body_complete = True
            return message

        async def diagnostic_send(message):
            if message.get("type") == "http.response.start":
                status = int(message.get("status", 0))
                if 400 <= status < 500:
                    details = self._request_diagnostics(
                        scope,
                        bytes(body_prefix),
                        body_bytes,
                        body_hash.hexdigest(),
                        body_complete,
                        status,
                    )
                    LOGGER.warning(
                        "mcp_streamable_http_4xx diagnostics=%s",
                        json.dumps(details, sort_keys=True),
                    )
            await send(message)

        await self._streamable_app(scope, diagnostic_receive, diagnostic_send)

    # 이 서버(mcp 1.28.1, v1 계열)가 실제로 말할 수 있는 MCP 프로토콜 리비전 목록이다.
    # 2026-07-28 은 SDK v2 부터 지원되므로 여기에 넣으면 안 된다. 넣으면 거짓 광고가 되어
    # 클라이언트가 신 프로토콜로 말을 걸고 이어지는 요청이 전부 깨진다.
    LEGACY_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

    async def _maybe_answer_server_discover(self, scope, receive, send):
        """MCP 2026-07-28 의 `server/discover` 요청이면 직접 응답한다(임시 폴백).

        2026-07-28 리비전은 initialize 핸드셰이크를 없애고 server/discover 를 필수로 만들었다.
        v1 계열 SDK 는 그 메서드를 몰라 400 을 돌려주고, 그 때문에 커넥터 신규 등록이 실패한다.
        여기서 그 요청만 가로채 "이 서버가 실제로 말할 수 있는 구 버전 목록"을 돌려주면,
        클라이언트가 구 리비전으로 내려와 기존 경로로 정상 접속한다.

        반환값은 (처리했는가, 하위 앱에 넘길 receive) 튜플이다. 처리하지 않은 경우에는
        읽어 버린 본문을 그대로 다시 흘려보내는 receive 를 돌려준다. 이것이 없으면
        하위 MCP 앱이 빈 본문을 받게 되어 **현재 살아 있는 모든 연결이 끊긴다.**
        """
        messages: list[dict] = []
        body = bytearray()
        while True:
            message = await receive()
            messages.append(message)
            if message.get("type") != "http.request":
                break  # http.disconnect 등은 더 읽지 않는다.
            body.extend(message.get("body", b""))
            if not message.get("more_body", False):
                break

        async def replay_receive():
            """읽어 둔 메시지를 순서대로 돌려주고, 소진되면 원래 receive 로 넘어간다."""
            if messages:
                return messages.pop(0)
            return await receive()

        try:
            payload = json.loads(bytes(body))
        except (ValueError, UnicodeDecodeError):
            return False, replay_receive  # JSON 이 아니면 건드리지 않는다.
        if not isinstance(payload, dict) or payload.get("method") != "server/discover":
            return False, replay_receive  # 다른 메서드는 원래대로 하위 앱이 처리한다.

        # MCP 2026-07-28 DiscoverResult 규격에 맞춰 응답한다.
        # supportedVersions 에 2026-07-28 이 없으므로 클라이언트는 구 리비전을 골라 재시도한다.
        result = {
            "resultType": "complete",
            "supportedVersions": list(self.LEGACY_PROTOCOL_VERSIONS),
            "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
            "ttlMs": 60000,
            "cacheScope": "session",
            "_meta": {
                "io.modelcontextprotocol/serverInfo": {
                    "name": "sps-harness",
                    "version": "1.0",
                }
            },
        }
        answer = json.dumps(
            {"jsonrpc": "2.0", "id": payload.get("id"), "result": result},
            ensure_ascii=False,
        ).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(answer)).encode("latin1")),
            ],
        })
        await send({"type": "http.response.body", "body": answer})
        LOGGER.info(
            "server/discover 폴백 응답을 보냈습니다. path=%s supported=%s",
            scope.get("path", ""),
            ",".join(self.LEGACY_PROTOCOL_VERSIONS),
        )
        return True, None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self._run_combined_lifespan(scope, receive, send)
            return
        if scope["type"] == "http":
            path = scope.get("path", "")
            
            # [신규 추가] /agent/chat -> 8012번 LangGraph 에이전트로 전달
            if path.startswith(("/agent/chat", "/gmail")):
                import httpx
                body = bytearray()
                while True:
                    msg = await receive()
                    body.extend(msg.get("body", b""))
                    if not msg.get("more_body", False):
                        break
                req_headers = {k.decode("latin1"): v.decode("latin1") for k, v in scope.get("headers", []) if k.lower() not in (b"host", b"content-length")}
                async with httpx.AsyncClient() as client:
                    resp = await client.request(method=scope["method"], url=f"http://127.0.0.1:8012{path}" + (f"?{scope['query_string'].decode('latin1')}" if scope.get("query_string") else ""), headers=req_headers, content=bytes(body), timeout=600.0)
                    res_headers = [(k.encode("latin1"), v.encode("latin1")) for k, v in resp.headers.items() if k.lower() != "content-length"]
                    res_headers.append((b"content-length", str(len(resp.content)).encode("latin1")))
                    await send({"type": "http.response.start", "status": resp.status_code, "headers": res_headers})
                    await send({"type": "http.response.body", "body": resp.content})
                return

            # MCP 경로의 POST 만 검사한다. server/discover 면 여기서 직접 답하고,
            # 아니면 읽어 둔 본문을 그대로 흘려보내는 receive 로 바꿔 하위 앱에 넘긴다.
            if scope.get("method") == "POST" and (path == "/mcp" or path.startswith("/mcp/")):
                handled, replay_receive = await self._maybe_answer_server_discover(
                    scope, receive, send
                )
                if handled:
                    return
                receive = replay_receive

            if path == "/sse" or path == "/messages" or path.startswith("/messages/"):
                await self._sse_app(scope, receive, send)
                return
            for profile_name, profile_app in self._profile_streamable_apps.items():
                if (
                    path == f"/mcp/{profile_name}"
                    or path.startswith(f"/mcp/{profile_name}/")
                    or path == f"/.well-known/oauth-protected-resource/mcp/{profile_name}"
                ):
                    await profile_app(scope, receive, send)
                    return
            if path == "/mcp":
                await self._call_mcp_with_diagnostics(scope, receive, send)
                return
        await self._streamable_app(scope, receive, send)

_TRANSPORT_SECURITY = _transport_security_settings(OAUTH_SETTINGS)
dev_mcp = create_profile_server(
    "dev",
    instructions=mcp.instructions or "",
    oauth_settings=OAUTH_SETTINGS,
    oauth_provider=OAUTH_PROVIDER,
    transport_security=_TRANSPORT_SECURITY,
)
db_mcp = create_profile_server(
    "db",
    instructions=mcp.instructions or "",
    oauth_settings=OAUTH_SETTINGS,
    oauth_provider=OAUTH_PROVIDER,
    transport_security=_TRANSPORT_SECURITY,
)
ops_mcp = create_profile_server(
    "ops",
    instructions=mcp.instructions or "",
    oauth_settings=OAUTH_SETTINGS,
    oauth_provider=OAUTH_PROVIDER,
    transport_security=_TRANSPORT_SECURITY,
)
PROFILE_SERVERS: dict[str, FastMCP] = {
    "dev": dev_mcp,
    "db": db_mcp,
    "ops": ops_mcp,
}

app = _CombinedMcpHttpApp(mcp, profile_servers=PROFILE_SERVERS)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
