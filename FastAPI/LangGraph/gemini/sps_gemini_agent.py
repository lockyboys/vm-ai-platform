# /data/vm_project/FastAPI/LangGraph/gemini/sps_gemini_agent.py
# 
"""FastAPI를 사용해 SPS Harness MCP 및 Gmail API 답을 구하는 대화형 에이전트 서버."""
from __future__ import annotations
from contextlib import asynccontextmanager

import argparse
import os
import sys
import base64
import json
import asyncio
import traceback
import httpx
from starlette.requests import Request as FastAPIRequest
from starlette.responses import Response as FastAPIResponse
from pathlib import Path
from typing import Annotated, Any, TypedDict
from uuid import uuid4
from email.mime.text import MIMEText

# FastAPI 관련 임포트 추가
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field
import uvicorn

PROJECT_ROOT = Path("/data/vm_project")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from dotenv import load_dotenv
from langchain_google_genai import ChatGoogleGenerativeAI
try:
    from langchain_ollama import ChatOllama
except ImportError:  # Ollama fallback is optional for Gemini-only deployments.
    ChatOllama = None
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import Resource, build

load_dotenv(PROJECT_ROOT / ".env")

# 목적: CommonAuth가 보호된 서비스 환경의 공유 서명 키를 읽게 합니다.
# 주의: 소스 기본 키를 두지 않으며, 키가 없으면 CommonAuth가 실패 처리합니다.

from common.auth import AuthenticationError, CommonAuth
from common.common_function import WebSearchUnavailable, web_search
from common.persona_source import PERSONA_NAMES, PersonaSource

MCP_SERVER_URL = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8000/mcp")

MCP_AUTH_SERVER_URL = "http://127.0.0.1:8000"


MCP_URL = os.getenv("SPS_MCP_URL", "http://127.0.0.1:8000/mcp")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
LLM_PROVIDER = os.getenv("SPS_LLM_PROVIDER", "auto").strip().lower()
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e4b").strip()
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip()
OLLAMA_TIMEOUT_SECONDS = int(os.getenv("SPS_OLLAMA_TIMEOUT_SECONDS", "120"))
OLLAMA_FALLBACK_ENABLED = os.getenv("SPS_OLLAMA_FALLBACK_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}
AGENT_TIMEOUT_SECONDS = int(os.getenv("SPS_GEMINI_AGENT_TIMEOUT_SECONDS", "120"))
AGENT_RECURSION_LIMIT = int(os.getenv("SPS_GEMINI_AGENT_RECURSION_LIMIT", "12"))
# CLI와 API 모두 프로세스 환경의 토큰을 사용하며 파일에 저장하지 않는다.
BEARER_TOKEN = os.getenv("SPS_MCP_BEARER_TOKEN", "").strip()

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]

SYSTEM_PROMPT = """
너는 SPS 개발을 지원하는 LangChain 기반 AI 비서(Agent)다.
1. SPS Harness MCP 도구를 사용해 Repository와 등록 정보를 확인한다.
2. Verified SQL에 등록되지 않은 임의 SQL을 실행하지 않는다.
3. 메일(Gmail) 조회 및 발송 명령이 떨어지면 read_recent_emails 및 send_gmail 도구를 활용한다.
4. 최신 외부 정보가 필요하면 공통 tavily_search 도구를 사용하며 검색 불가 시 추측하지 않는다.
5. 전문 역할이 필요하면 persona_prompt로 저장된 13개 Markdown 페르소나 원문을 읽는다.
"""

# FastAPI 앱 객체 선언
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware


# --- lifespan 이벤트 (초기화 오류 방지) ---
@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        print("🔥 FastAPI 앱 초기화 시작...")
    except Exception as e:
        print(f"⚠️ 초기화 오류 무시 (서버 기동 유지): {e}")
    yield
    print("🔥 FastAPI 앱 종료...")

app = FastAPI(title="SPS Agent Gateway Server", lifespan=lifespan)

# 전역 에이전트 및 도구 관리를 위한 변수
agent_instance = None
agent_tools: list[Any] = []

def generate_and_inject_jwt(user_id: str = "jeaje") -> str:
    auth = CommonAuth()
    token = auth.issue_access_token(user_id)
    global BEARER_TOKEN
    BEARER_TOKEN = token
    os.environ["SPS_MCP_BEARER_TOKEN"] = token
    return token

def create_mcp_client() -> MultiServerMCPClient:
    # 프로세스 시작 시 주입된 토큰은 만료·회전됐을 수 있어 MCP 연결마다 새로 발급합니다.
    # 발급은 CommonAuth 환경 설정을 사용하며 비밀값이나 토큰을 로그에 남기지 않습니다.
    # 검증된 현재 토큰의 주체를 보존한 채 갱신한다. 만료·무효 토큰은 설정 주체로 재발급한다.
    subject = os.getenv("SPS_AGENT_SUBJECT_ID", "jeaje")
    if BEARER_TOKEN:
        try:
            subject = CommonAuth().verify_token(BEARER_TOKEN, expected_type="access")["sub"]
        except AuthenticationError:
            pass
    import time, httpx

    class _DynamicCommonAuth(httpx.Auth):
        # MCP 요청 시 토큰 만료를 감지해 50분마다 자동 재발급하는 httpx 인증기
        def __init__(self, subj: str) -> None:
            self._subject = subj
            self._token = ""
            self._issued_at = 0.0

        def auth_flow(self, request: httpx.Request):
            if not self._token or (time.time() - self._issued_at > 3000):
                self._token = generate_and_inject_jwt(self._subject)
                self._issued_at = time.time()
            request.headers["Authorization"] = f"Bearer {self._token}"
            yield request

    return MultiServerMCPClient({
        "sps_harness": {
            "transport": "streamable_http",
            "url": os.getenv("SPS_MCP_URL", MCP_URL),
            "headers": {
                "Accept": "application/json, text/event-stream",
                "User-Agent": "SPS-Gemini-Agent/1.0",
            },
            "auth": _DynamicCommonAuth(subject),
        }
    })



def validate_environment(*, require_gemini: bool = True) -> None:
    """CLI 접속 전에 토큰 형식과 필요한 공급자 키만 검증한다. 비밀값은 출력하지 않는다."""
    if len(BEARER_TOKEN.split(".")) != 3 or not all(BEARER_TOKEN.split(".")):
        raise RuntimeError("SPS_MCP_BEARER_TOKEN must be a three-part JWT")
    gemini_key_set = bool(os.getenv("GOOGLE_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip())
    if require_gemini and LLM_PROVIDER == "gemini" and not gemini_key_set:
        raise RuntimeError("GOOGLE_API_KEY or GEMINI_API_KEY is required")
    if require_gemini and LLM_PROVIDER not in {"auto", "both", "gemini", "ollama"}:
        raise RuntimeError("SPS_LLM_PROVIDER must be auto, both, gemini, or ollama")


def issue_common_auth_token(user_id: str) -> None:
    """명시한 주체의 토큰을 발급한다. 발급 실패 시 기존 환경 토큰은 유지한다."""
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("CommonAuth user_id must not be empty")
    generate_and_inject_jwt(user_id.strip())


async def _invoke_graph(graph, query: str, thread_id: str) -> str:
    """CLI·API 공통 실행 경로; Gemini quota 시 Ollama로 한 번만 전환한다."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must not be empty")

    async def invoke_once(target_graph) -> str:
        result = await asyncio.wait_for(
            target_graph.ainvoke(
                {"messages": [SystemMessage(content=SYSTEM_PROMPT), HumanMessage(content=query)],
                 "thread_id": thread_id},
                config={"configurable": {"thread_id": thread_id},
                        "recursion_limit": AGENT_RECURSION_LIMIT},
            ),
            timeout=AGENT_TIMEOUT_SECONDS,
        )
        messages = result.get("messages", [])
        if not messages:
            raise RuntimeError("LLM returned no messages")
        response = extract_message_content(getattr(messages[-1], "content", messages[-1]))
        if not response.strip():
            raise RuntimeError("LLM returned an empty response")
        return response

    try:
        return await invoke_once(graph)
    except Exception as error:
        error_text = str(error).upper()
        quota_error = any(marker in error_text for marker in (
            "RESOURCE_EXHAUSTED", "402", "429", "QUOTA", "PREPAYMENT", "CREDITS DEPLETED"
        ))
        if not (quota_error and OLLAMA_FALLBACK_ENABLED and LLM_PROVIDER != "ollama"):
            raise
        if ChatOllama is None:
            raise RuntimeError("Gemini quota exhausted; Ollama fallback is not installed") from error
        if not agent_tools:
            raise RuntimeError("Gemini quota exhausted; no MCP tools are available for Ollama fallback") from error
        print(f"⚠️ Gemini quota 오류 감지: Ollama로 1회 전환합니다 ({OLLAMA_BASE_URL}, {OLLAMA_MODEL})")
        fallback_graph = build_graph(create_ollama_model(), agent_tools)
        try:
            return await invoke_once(fallback_graph)
        except Exception as fallback_error:
            raise RuntimeError(
                f"Gemini quota exhausted and Ollama fallback failed: {fallback_error}"
            ) from fallback_error


async def run_agent(user_query: str, thread_id: str = "sps-gemini-cli",
                    subject_id: str | None = None) -> None:
    """기존 CLI 진입점을 복구하고 API와 동일한 그래프로 요청을 실행한다."""
    if subject_id:
        issue_common_auth_token(subject_id)
    validate_environment()
    graph, _ = await create_agent()
    print(await _invoke_graph(graph, user_query, thread_id))


async def main() -> None:
    """MCP만 점검하는 CLI와 일반 대화를 분리하고 예외 원문·토큰은 노출하지 않는다."""
    parser = argparse.ArgumentParser(description="SPS Gemini LangGraph Agent")
    parser.add_argument("query", nargs="*")
    parser.add_argument("--thread-id", default="sps-gemini-cli")
    parser.add_argument("--common-auth-user")
    parser.add_argument("--check-mcp", action="store_true")
    args = parser.parse_args()
    try:
        if args.common_auth_user:
            issue_common_auth_token(args.common_auth_user)
        if args.check_mcp:
            validate_environment(require_gemini=False)
            loaded_tools = await asyncio.wait_for(
                create_mcp_client().get_tools(), timeout=AGENT_TIMEOUT_SECONDS)
            print(f"MCP_OK tools={len(loaded_tools)}")
        else:
            await run_agent(" ".join(args.query).strip() or "SPS MCP 상태를 확인해줘.",
                            args.thread_id, args.common_auth_user)
    except Exception as error:
        pending, details = [error], []
        while pending:
            current = pending.pop()
            children = getattr(current, "exceptions", ())
            if children:
                pending.extend(children)
                continue
            status = getattr(getattr(current, "response", None), "status_code", None)
            details.append(f"HTTP {status}" if status is not None else type(current).__name__)
        print("MCP_AGENT_FAILED: " + ", ".join(sorted(set(details))), file=sys.stderr)
        raise SystemExit(1) from None

# ==========================================
# 에이전트 인스턴스 안전 로드 함수
# 청크/스트림 대응 안전한 에이전트 빌더 2026.10.13
# ==========================================
async def get_or_create_agent():
    global agent_instance, agent_tools
    if agent_instance is not None:
        return agent_instance
    
    print("🔄 에이전트 빌드 시작...")
    mcp_tools = []

    try:
        # 충분한 여유(10초)를 두고 청크/스트림 도구 스키마를 온전히 수신
        client = create_mcp_client()
        mcp_tools = await asyncio.wait_for(client.get_tools(), timeout=10.0)
        print(f"🎉 [성공] 총 {len(mcp_tools)}개의 SPS Harness MCP 도구를 정상 장착했습니다!")
    except Exception as e:
        # TaskGroup 예외의 하위 원인만 기록하며 인증 헤더·토큰은 출력하지 않습니다.
        traceback.print_exception(type(e), e, e.__traceback__)
        print(f"⚠️ [주의] MCP 도구 수신 지연/실패 ({e}), 우선 기본 Gmail 도구로 작동합니다.")

    all_tools = mcp_tools + [read_recent_emails, send_gmail, tavily_search, persona_prompt]
    agent_tools = all_tools
    print(f"🛠️ [최종 상태] 에이전트에 바인딩된 총 도구 수: {len(all_tools)}개")

    # 2. Gmail 기본 도구 탑재
    all_tools = mcp_tools + [read_recent_emails, send_gmail, tavily_search, persona_prompt]
    agent_instance = create_agent_graph(all_tools)
    print("🤖 [SPS AI Agent] 에이전트 준비 완료!")

    agent_instance = create_agent_graph(all_tools)
    return agent_instance

# ==========================================
# Gmail API 도구
# ==========================================
def get_gmail_service() -> Resource:
    creds = None
    token_path = PROJECT_ROOT / "token.json"
    creds_path = PROJECT_ROOT / "credentials.json"

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            if not creds_path.exists():
                raise FileNotFoundError(f"{creds_path} 파일이 없습니다.")
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
            creds = flow.run_local_server(port=0)
        with open(token_path, "w", encoding="utf-8") as token_file:
            token_file.write(creds.to_json())
    return build("gmail", "v1", credentials=creds)

def _extract_body(payload: dict) -> str:
    body_data = ""
    parts = payload.get("parts", [])
    if "body" in payload and payload["body"].get("data"):
        return base64.urlsafe_b64decode(payload["body"]["data"].encode("ASCII")).decode("utf-8", errors="replace")
    for part in parts:
        mime_type = part.get("mimeType", "")
        if mime_type == "text/plain" and part.get("body", {}).get("data"):
            return base64.urlsafe_b64decode(part["body"]["data"].encode("ASCII")).decode("utf-8", errors="replace")
        elif "parts" in part:
            nested = _extract_body(part)
            if nested: return nested
    return body_data

@tool
def read_recent_emails(max_results: int = 3) -> str:
    """최근 Gmail 목록을 조회하고 파싱하여 요약 정보를 반환합니다."""
    try:
        service = get_gmail_service()
        results = service.users().messages().list(userId="me", maxResults=max_results).execute()
        messages = results.get("messages", [])
        if not messages: return "조회된 메일이 없습니다."

        output = [f"📬 최근 이메일 {len(messages)}건 조회 결과:"]
        for idx, msg_meta in enumerate(messages, start=1):
            msg = service.users().messages().get(userId="me", id=msg_meta["id"], format="full").execute()
            payload = msg.get("payload", {})
            headers = {h["name"].lower(): h["value"] for h in payload.get("headers", []) if h["name"].lower() in ["from", "to", "subject", "date"]}
            body = _extract_body(payload)
            output.append(f"\n[메일 #{idx}] 제목: {headers.get('subject', '제목 없음')} / 보낸사람: {headers.get('from', 'N/A')}\n본문: {body.strip()[:200]}...")
        return "\n".join(output)
    except Exception as e:
        return f"❌ 메일 조회 실패: {str(e)}"

@tool
def send_gmail(recipient: str, subject: str, content: str) -> str:
    """지정된 수신자에게 이메일을 발송합니다."""
    try:
        service = get_gmail_service()
        message = MIMEText(content, _charset="utf-8")
        message["to"] = recipient
        message["from"] = "me"
        message["subject"] = subject
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")
        sent_message = service.users().messages().send(userId="me", body={"raw": raw_message}).execute()
        return f"✅ 메일 전송 성공 (ID: {sent_message.get('id')})"
    except Exception as e:
        return f"❌ 메일 전송 실패: {str(e)}"

@tool
def tavily_search(query: str, max_results: int = 5) -> str:
    """common.common_function.web_search를 통해 Tavily 검색 결과를 JSON으로 반환합니다."""
    try:
        return json.dumps(
            {"results": web_search(query, max_results=max_results)},
            ensure_ascii=False,
        )
    except (ValueError, WebSearchUnavailable) as error:
        return json.dumps(
            {"error": type(error).__name__, "message": str(error)},
            ensure_ascii=False,
        )


@tool
def persona_prompt(persona_name: str) -> str:
    """config.py가 지정한 Markdown 원문에서 SPS 페르소나 하나를 읽습니다."""
    name = persona_name.strip().upper() if isinstance(persona_name, str) else ""
    if name not in PERSONA_NAMES:
        return json.dumps(
            {"error": "ValueError", "message": "unknown persona"},
            ensure_ascii=False,
        )
    return PersonaSource().load(name)


# ==========================================
# 에이전트 설정
# ==========================================
def create_gemini_model() -> ChatGoogleGenerativeAI:
    return ChatGoogleGenerativeAI(model=GEMINI_MODEL, temperature=0, max_retries=2)

def create_ollama_model():
    if ChatOllama is None:
        raise RuntimeError("langchain-ollama is not installed")
    return ChatOllama(
        model=OLLAMA_MODEL,
        base_url=OLLAMA_BASE_URL,
        temperature=0,
        client_kwargs={"timeout": OLLAMA_TIMEOUT_SECONDS},
    )

def create_primary_model():
    """auto/both/gemini은 Gemini를 도구 실행 모델로 사용한다."""
    if LLM_PROVIDER == "ollama" or (
        LLM_PROVIDER == "auto"
        and not (os.getenv("GOOGLE_API_KEY", "").strip() or os.getenv("GEMINI_API_KEY", "").strip())
    ):
        return create_ollama_model()
    return create_gemini_model()

def create_agent_graph(tools: list[Any]):
    """선택된 공급자 모델 하나에 완전히 동일한 LangGraph와 도구를 적용한다."""
    return build_graph(create_primary_model(), tools)

class SimpleState(TypedDict, total=False):
    messages: Annotated[list[Any], add_messages]
    thread_id: str

def build_graph(model: Any, tools: list[Any]):
    """Gemini와 Ollama에 동일하게 적용되는 단일 LangGraph 실행 흐름."""
    model_with_tools = model.bind_tools(tools)
    
    async def rag_node(state: SimpleState) -> dict[str, list[Any]]:
        return {"messages": [await model_with_tools.ainvoke(state["messages"])]}
        
    async def verifier(state: SimpleState) -> dict[str, list[Any]]:
        # 검증 단계는 사용자 답변을 재생성하지 않고 마지막 모델 답변을 통과시킨다.
        # 재호출하면 원래 질문이 요약 요청으로 덮여 직접 대화 응답이 왜곡될 수 있다.
        return {"messages": [state["messages"][-1]]}
        
    builder = StateGraph(SimpleState)
    builder.add_node("rag_node", rag_node)
    builder.add_node("tools", ToolNode(tools))
    builder.add_node("verifier", verifier)
    builder.add_edge(START, "rag_node")
    builder.add_conditional_edges("rag_node", tools_condition, {"tools": "tools", "__end__": "verifier"})
    builder.add_edge("tools", "rag_node")
    builder.add_edge("verifier", END)
    return builder.compile(checkpointer=MemorySaver())


# ==============================================================================
# [참고: 방법 C] FastAPI 서버 구동 시 토큰 수동 발급/만료 문제를 없애는 최소 코드 보강안
# - 대상 파일: /data/vm_project/FastAPI/LangGraph/gemini/sps_gemini_agent.py
# - 목적: API 호출 시마다 subject_id(또는 기본 계정)로 토큰을 자동 갱신하여
#         900초 만료나 환경변수 누락 없이 SPS Harness MCP에 항상 접근하도록 보장합니다.
# - 주의점: 원본 보존 원칙에 따라 필요하실 때만 invoke_agent() 상단에 2줄을 추가하세요.
# ==============================================================================

async def invoke_agent(
    query: str,
    thread_id: str,
    subject_id: str | None = None,
) -> tuple[str, int]:
    """요청 1건을 LangGraph 에이전트로 실행한다."""

    # [추가] API 모드에서도 매 요청 시 유효한 CommonAuth 토큰을 자동 발급·적용 (900초 만료 방지)
    auth_user = subject_id or os.getenv("SPS_AGENT_SUBJECT_ID", "jeaje")
    issue_common_auth_token(auth_user)

    # 기존 로직 동일: 환경변수 검증 후 MCP 클라이언트 생성 및 48개 도구 로드
    agent, tool_count = await create_agent()
    return await _invoke_graph(agent, query, thread_id), tool_count

async def create_agent():
    global agent_tools
    mcp_tools = []
    try:
        client = create_mcp_client()
        mcp_tools = await asyncio.wait_for(client.get_tools(), timeout=5.0)
        print(f"✅ [MCP] 도구 로드 성공! ({len(mcp_tools)}개 도구)")
    except Exception as e:
        print(f"⚠️ [MCP] 도구 로드 실패 또는 건너뜀 (사유: {e})")

    all_tools = mcp_tools + [read_recent_emails, send_gmail, tavily_search, persona_prompt]
    agent_tools = all_tools
    print(f"🛠️ 최종 탑재된 총 도구 개수: {len(all_tools)}")
    return create_agent_graph(all_tools), len(mcp_tools)


def extract_message_content(content: Any) -> str:
    if isinstance(content, str): return content
    if isinstance(content, list):
        return "\n".join([item["text"] if isinstance(item, dict) and "text" in item else str(item) for item in content])
    return str(content)

# ==========================================
# FastAPI HTTP 엔드포인트 정의
# ==========================================

class MailSendRequest(BaseModel):
    recipient: str
    subject: str
    content: str

class ChatRequest(BaseModel):
    # Validate direct HTTP commands before running Gemini; preserve the user_input contract.
    user_input: str = Field(strict=True, min_length=1, max_length=20_000, pattern=r"\S")

# ----------------------------------------------------
# 목적: FastAPI lifespan 이벤트 처리 (on_event 대체)
# 이유: DeprecationWarning 해결 및 초기화 실패 방지
# 주의점: 백그라운드 태스크나 외부 연결 실패 시 서버 기동을 막지 않도록 예외 처리
# ----------------------------------------------------
@app.on_event("startup")
async def startup_event():
    """서버 기동 시 백그라운드로 안전하게 에이전트 준비"""
    print("🔥 FastAPI 앱 초기화 시작...")
    try:
        generate_and_inject_jwt("jeaje")
        import asyncio
        asyncio.create_task(get_or_create_agent())
    except Exception as e:
        print(f"❌ 초기화 중 에러: {e}")

def require_agent_bearer(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    """Require a valid CommonAuth access token before exposing sensitive agent APIs."""
    # 목적: 에이전트와 Gmail 경로에서 인증을 먼저 강제해 익명 호출을 차단합니다.
    # 주의: 서명 키는 소스에 저장하지 않고 보호된 서비스 환경에서 읽습니다.
    if not authorization:
        raise HTTPException(status_code=401, detail="Authentication required", headers={"WWW-Authenticate": "Bearer"})

    scheme, separator, token = authorization.partition(" ")
    if not separator or scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(status_code=401, detail="Invalid bearer token", headers={"WWW-Authenticate": "Bearer"})
    try:
        return CommonAuth().verify_token(token.strip(), expected_type="access")
    except AuthenticationError:
        raise HTTPException(status_code=401, detail="Invalid bearer token", headers={"WWW-Authenticate": "Bearer"}) from None
    except RuntimeError:
        # 설정 오류는 인증 우회 대신 서비스 설정 오류로 닫힌 실패 처리합니다.
        raise HTTPException(status_code=503, detail="Authentication configuration unavailable") from None
    
@app.get("/gmail/read")
#async def api_read_recent_emails(max_results: int = Query(default=3)):
async def api_read_recent_emails(
    max_results: int = Query(default=3),
    # Gmail 데이터는 인증된 요청에만 공개합니다.
    _authenticated_claims: dict[str, Any] = Depends(require_agent_bearer),
):
    """최근 이메일 읽기 엔드포인트"""
    try:
        import asyncio
        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, read_recent_emails.invoke, {"max_results": max_results})
        return {"result": res}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/gmail/send")
# async def api_send_gmail(req: MailSendRequest):
async def api_send_gmail(
    req: MailSendRequest,
    # 인증 실패 시 메일 발송 핸들러에 진입하지 않도록 합니다.
    _authenticated_claims: dict[str, Any] = Depends(require_agent_bearer),
):
    """이메일 전송 엔드포인트"""
    try:
        import asyncio
        loop = asyncio.get_event_loop()
        res = await loop.run_in_executor(None, send_gmail.invoke, {
            "recipient": req.recipient,
            "subject": req.subject,
            "content": req.content
        })
        return {"result": res}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/agent/chat")
async def api_chat_agent(
    req: ChatRequest,
    _authenticated_claims: dict[str, Any] = Depends(require_agent_bearer),
):
    """에이전트와의 대화 및 도구 사용 엔드포인트"""
    try:
        # 에이전트가 아직 없으면 즉시 생성
        current_agent = await get_or_create_agent()
        
        import asyncio
        thread_id = str(uuid4())
        # MCP/CLI와 API가 동일한 입력·스레드·시간 제한·빈 응답 검증을 사용한다.
        return {"result": await _invoke_graph(current_agent, req.user_input, thread_id)}
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

MCP_AUTH_SERVER_URL = "http://127.0.0.1:8000"

# 1. OpenID 및 OAuth 메타데이터 포워딩
@app.get("/.well-known/{path:path}")
async def proxy_well_known(path: str, request: FastAPIRequest):
    async with httpx.AsyncClient() as client:
        resp = await client.get(f"{MCP_AUTH_SERVER_URL}/.well-known/{path}", params=dict(request.query_params))
        return FastAPIResponse(content=resp.content, status_code=resp.status_code, media_type=resp.headers.get("content-type"))

# 2. OAuth 토큰 및 인증 포워딩
@app.api_route("/authorize", methods=["GET", "POST"])
@app.api_route("/token", methods=["POST"])
async def proxy_oauth(request: FastAPIRequest):
    async with httpx.AsyncClient() as client:
        body = await request.body()
        resp = await client.request(
            method=request.method,
            url=f"{MCP_AUTH_SERVER_URL}{request.url.path}",
            headers=dict(request.headers),
            content=body
        )
        return FastAPIResponse(content=resp.content, status_code=resp.status_code, media_type=resp.headers.get("content-type"))

# 3. MCP Messages 포워딩
@app.post("/messages")
async def proxy_messages(request: FastAPIRequest):
    async with httpx.AsyncClient() as client:
        body = await request.body()
        resp = await client.post(
            f"{MCP_AUTH_SERVER_URL}/messages", 
            headers=dict(request.headers), 
            content=body
        )
        return FastAPIResponse(content=resp.content, status_code=resp.status_code, media_type=resp.headers.get("content-type"))

# 4. MCP 통합 엔드포인트 포워딩 (/mcp)
@app.api_route("/mcp", methods=["GET", "POST"])
async def proxy_mcp(request: FastAPIRequest):
    async with httpx.AsyncClient() as client:
        body = await request.body()
        # resp = await client.request(
        #     method=request.method,
        #     url=f"{MCP_AUTH_SERVER_URL}/mcp",
        #     headers=dict(request.headers),
        #     content=body,
        #     timeout=60.0
        # )
        # proxy_mcp 함수에서:
        resp = await client.request(
            method=request.method,
            url=f"{MCP_AUTH_SERVER_URL}/mcp",
            headers=dict(request.headers), # <--- [원인!]
            content=body
        )
        return FastAPIResponse(
            content=resp.content, 
            status_code=resp.status_code, 
            media_type=resp.headers.get("content-type")
        )


# SSE 스트림 포워딩 추가
@app.get("/sse")
async def proxy_sse(request: FastAPIRequest):
    async with httpx.AsyncClient() as client:
        # 8000번의 실제 sse 엔드포인트로 전달 (필요시 /mcp 또는 /sse)
        req = client.build_request("GET", f"{MCP_AUTH_SERVER_URL}/sse", headers=dict(request.headers), timeout=None)
        resp = await client.send(req, stream=True)
        return FastAPIResponse(content=await resp.aread(), status_code=resp.status_code, media_type=resp.headers.get("content-type"))



if __name__ == "__main__":
    # uvicorn.run(app, host="0.0.0.0", port=8012)  <-- 이 부분을 주석 처리!
    asyncio.run(main()) # 순수 CLI 처리 로직만 남겨둠
