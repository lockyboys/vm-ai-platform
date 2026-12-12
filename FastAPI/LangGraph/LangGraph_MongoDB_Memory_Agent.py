"""
LangGraph Long-term Memory Agent with MongoDB Persistence & Standalone Path Setup

주요 기능:
1. 단독 실행(PYTHONPATH 미지정) 환경에서도 프로젝트 루트(common, core)를 자동 인식하도록 sys.path 설정
2. secrets.env 및 .env 런타임 환경 로드와 API 키 / Gemini 모델명 자동 정규화(load_runtime_environment)
3. CommonDatabase(connect_mariadb=False, connect_mongodb=True)를 통한 MongoDB 전용 연결 및 역할 폴백
4. LangGraph StateGraph 기반의 RAG(FAISS) + 도구 호출(Tavily, Gmail, Google Calendar) + 검증(Verifier) 파이프라인
5. 대화 턴별 질문, 최종 답변, 약관 RAG 컨텍스트, 세션 메타데이터를 MongoDB 컬렉션에 영구 저장(save_turn_to_mongodb)
6. thread_id 기준 과거 대화 이력 조회(load_recent_turns_from_mongodb) 및 try-finally 커넥션 안전 해제
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Sequence

# =============================================================================
# 1. 프로젝트 루트 경로 등록 (단독 실행 시 ModuleNotFoundError 방지)
# =============================================================================
CURRENT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CURRENT_DIR.parents[1]

# FastAPI/LangGraph/LangGraph_MongoDB_Memory_Agent.py 기준으로 parents[1]이 /data/vm_project
for path_candidate in (PROJECT_ROOT, CURRENT_DIR):
    path_str = str(path_candidate)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)

from dotenv import load_dotenv
from langchain_community.document_loaders import PyMuPDFLoader
from langchain_community.vectorstores import FAISS
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_tavily import TavilySearch
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, MessagesState, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

# 공통 DB 프레임워크 및 로거 임포트
from common.common_function import logger
from common.database import CommonDatabase

# =============================================================================
# 2. 환경변수 로드 및 Google API 키 / Gemini 모델명 정규화
# =============================================================================
SUPPORTED_GEMINI_MODELS = {
    "gemini-1.5-flash",
    "gemini-1.5-pro",
    "gemini-2.0-flash",
    "gemini-2.0-flash-exp",
    "gemini-1.0-pro",
}


def load_runtime_environment(
    env_file: str | Path | None = None,
    extra_env_paths: Sequence[str | Path] | None = None,
    **kwargs: Any,
) -> dict[str, str]:
    """런타임 환경변수(.env, secrets.env)를 로드하고 Google API 키 및 Gemini 모델명을 정규화한다.

    목적:
        - 지정 파일, 기본 후보 파일 및 extra_env_paths 경로의 환경변수를 순차적으로 로드
        - GEMINI_API_KEY와 GOOGLE_API_KEY 단일화 및 미지원 Gemini 모델명을 기본 모델로 보정
    입력:
        - env_file: 특정 단일 env 파일 경로 (선택 사항)
        - extra_env_paths: 추가로 로드할 env/secrets 파일 경로 목록 (선택 사항)
        - kwargs: 하위 호환 및 확장 인자 수용
    출력:
        - dict[str, str]: 정규화된 주요 환경변수 맵 (GOOGLE_API_KEY, GEMINI_MODEL)
    주의점:
        - 파일이 실제 존재할 때만 load_dotenv를 override=True로 실행
    """
    loaded: dict[str, str] = {}
    paths_to_load: list[Path] = []

    if env_file:
        paths_to_load.append(Path(env_file))
    else:
        # 프로젝트 루트와 현재 디렉터리의 .env 및 secrets.env 순차 로드 후보군
        candidate_paths = [
            PROJECT_ROOT / ".env",
            PROJECT_ROOT / "secrets.env",
            CURRENT_DIR / ".env",
            CURRENT_DIR / "secrets.env",
        ]
        paths_to_load.extend(candidate_paths)

    # 테스트 러너 또는 외부에서 주입된 추가 환경 파일 경로 병합
    if extra_env_paths:
        for extra_path in extra_env_paths:
            paths_to_load.append(Path(extra_path))

    for target_path in paths_to_load:
        if target_path.exists():
            load_dotenv(dotenv_path=target_path, override=True)

    # GOOGLE_API_KEY와 GEMINI_API_KEY 동시 설정 시 우선순위 통일 및 단일화
    active_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if active_key:
        os.environ["GOOGLE_API_KEY"] = active_key
        os.environ.pop("GEMINI_API_KEY", None)
        loaded["GOOGLE_API_KEY"] = active_key

    # 비정상 GEMINI_MODEL 정규화 (예: 지원되지 않는 모델을 gemini-1.5-flash로 폴백)
    raw_model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
    if raw_model not in SUPPORTED_GEMINI_MODELS:
        normalized_model = "gemini-1.5-flash"
        os.environ["GEMINI_MODEL"] = normalized_model
    else:
        normalized_model = raw_model
    loaded["GEMINI_MODEL"] = normalized_model

    return loaded


# 모듈 로드 시 기본 런타임 환경 로드 실행
load_runtime_environment()

# MongoDB 대화 이력 저장 대상 컬렉션명 (환경변수로 재정의 가능)
DEFAULT_MONGO_COLLECTION = os.getenv("LANGGRAPH_MONGO_COLLECTION", "agent_conversation_logs")


# =============================================================================
# 3. LangGraph 에이전트 상태(State) 정의
# =============================================================================
class AgentState(MessagesState):
    """그래프 노드 간 공유되는 대화 및 검증 상태."""

    rag_context: str
    draft_response: str
    verified_response: str


# =============================================================================
# 4. 다중 PDF 보험 약관 로드 및 FAISS 벡터 스토어(RAG) 구축
# =============================================================================
pdf_folder = CURRENT_DIR / "insurance_docs"
pdf_folder.mkdir(exist_ok=True)
pdf_files = list(pdf_folder.glob("*.pdf"))

all_docs = []
retriever = None

if pdf_files:
    logger.info(f"총 {len(pdf_files)}개의 보험 약관 PDF를 로드합니다.")
    for pdf in pdf_files:
        loader = PyMuPDFLoader(str(pdf))
        all_docs.extend(loader.load())

    splits = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
    ).split_documents(all_docs)

    resolved_api_key = os.getenv("GOOGLE_API_KEY")
    embedding_models_to_try = [
        "models/gemini-embedding-001",
        "gemini-embedding-001",
        "models/text-embedding-004",
    ]

    if resolved_api_key:
        for em_model in embedding_models_to_try:
            try:
                embeddings = GoogleGenerativeAIEmbeddings(
                    model=em_model,
                    google_api_key=resolved_api_key,
                )
                vectorstore = FAISS.from_documents(splits, embeddings)
                retriever = vectorstore.as_retriever(search_kwargs={"k": 3})
                logger.info(f"보험 약관 FAISS 벡터 스토어 구축 완료 (모델: {em_model})")
                break
            except Exception as embed_err:
                logger.warning(f"임베딩 모델 '{em_model}' 시도 실패: {embed_err}")
                continue

    if retriever is None:
        logger.warning("PDF RAG를 건너뛰고 Gmail, Calendar, Tavily 검색 모드로 계속 진행합니다.")
else:
    logger.warning(f"'{pdf_folder.name}' 폴더에 PDF가 없어 웹/메일/캘린더 검색 위주로 진행합니다.")


# =============================================================================
# 5. Google Workspace(Gmail & Calendar) 및 웹 검색 도구 정의
# =============================================================================
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]


def _get_google_credentials():
    """token.json 또는 credentials.json을 이용해 구글 OAuth 인증 객체를 생성하고 갱신한다."""
    token_file = CURRENT_DIR / "token.json"
    cred_file = CURRENT_DIR / "credentials.json"
    creds = None

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        logger.warning(
            "Google API 라이브러리가 필요합니다. "
            "'pip install google-api-python-client google-auth-oauthlib google-auth-httplib2'를 실행하세요."
        )
        return None

    if token_file.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), GOOGLE_SCOPES)
        except Exception as err:
            logger.warning(f"기존 token.json 로드 실패: {err}")

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                with open(token_file, "w", encoding="utf-8") as token_out:
                    token_out.write(creds.to_json())
            except Exception as ref_err:
                logger.warning(f"인증 토큰 갱신 실패: {ref_err}")
                creds = None

        if not creds:
            if cred_file.exists():
                try:
                    flow = InstalledAppFlow.from_client_secrets_file(str(cred_file), GOOGLE_SCOPES)
                    creds = flow.run_local_server(port=0)
                    with open(token_file, "w", encoding="utf-8") as token_out:
                        token_out.write(creds.to_json())
                    logger.info("Google OAuth 2.0 최초 인증 완료 및 token.json 저장 성공")
                except Exception as flow_err:
                    logger.warning(f"OAuth 인증 진행 중 오류: {flow_err}")
                    return None
            else:
                logger.info(f"'{cred_file.name}'이 없어 시뮬레이션 및 안내 모드로 전환합니다.")
                return None

    return creds


@tool
def search_gmail_messages(query: str) -> str:
    """사용자의 지메일(Gmail) 받은편지함에서 질의와 관련된 메일을 검색해 제목, 발신자, 일시, 요약을 반환한다."""
    logger.info(f"Gmail API 검색 실행: {query}")
    creds = _get_google_credentials()

    if not creds:
        rcv_dt = datetime.now() - timedelta(days=2, hours=3)
        return (
            f"[Gmail 연동 안내]\n"
            f"실제 계정 조회를 위해 'credentials.json'이 필요합니다.\n"
            f"(현재 시뮬레이션 모드로 '{query}' 관련 최근 메일을 조회합니다.)\n"
            f"- 발신처: 보상접수센터 (claim@insurance-support.com)\n"
            f"- 일시: {rcv_dt.strftime('%Y-%m-%d %H:%M')}\n"
            f"- 제목: [사고접수] '{query}' 관련 사고 경위서 및 현장 사진 접수 안내\n"
            f"- 본문 요약: 고객님께서 접수하신 '{query}' 상해 사고 서류가 접수되었습니다. 병원 영수증을 제출해 주세요."
        )

    try:
        from googleapiclient.discovery import build

        service = build("gmail", "v1", credentials=creds)
        response = service.users().messages().list(userId="me", q=query, maxResults=3).execute()
        messages = response.get("messages", [])

        if not messages:
            return f"[Gmail 검색 결과] '{query}' 검색어와 일치하는 수신 메일이 없습니다."

        results = []
        for msg_meta in messages:
            msg = service.users().messages().get(userId="me", id=msg_meta["id"], format="full").execute()
            headers = {h["name"].lower(): h["value"] for h in msg.get("payload", {}).get("headers", [])}
            subject = headers.get("subject", "(제목 없음)")
            sender = headers.get("from", "(발신자 불명)")
            date_val = headers.get("date", "")
            snippet = msg.get("snippet", "")

            results.append(
                f"- 제목: {subject}\n"
                f"  발신처: {sender}\n"
                f"  수신일시: {date_val}\n"
                f"  내용 요약: {snippet}"
            )

        return f"[Gmail 실제 수신함 조회 결과 ({len(results)}건)]\n" + "\n\n".join(results)
    except Exception as e:
        logger.error(f"Gmail API 직접 조회 실패: {e}")
        return f"[Gmail 조회 실패] 메일 조회 중 에러가 발생했습니다: {str(e)}"


@tool
def search_google_calendar(query: str) -> str:
    """사용자의 구글 캘린더(Google Calendar)에서 검색어와 관련된 일정을 조회한다."""
    logger.info(f"Google Calendar API 검색 실행: {query}")
    creds = _get_google_credentials()

    if not creds:
        visit_dt = datetime.now() - timedelta(days=1)
        return (
            f"[Google Calendar 연동 안내]\n"
            f"실제 계정 조회를 위해 'credentials.json'이 필요합니다.\n"
            f"(현재 시뮬레이션 모드로 '{query}' 관련 최근 일정을 조회합니다.)\n"
            f"- 일정명: [병원 진료] '{query}' 외래 진료 및 정밀 검사\n"
            f"- 일시: {visit_dt.strftime('%Y-%m-%d 오후 02:30')}\n"
            f"- 장소: 서울연세정형외과의원\n"
            f"- 메모: 진단서(S코드 기재 필수), X-ray 판독지, 진료비 영수증 발급 요청"
        )

    try:
        from googleapiclient.discovery import build

        service = build("calendar", "v3", credentials=creds)
        now = datetime.now(timezone.utc)
        time_min = (now - timedelta(days=30)).isoformat()
        time_max = (now + timedelta(days=60)).isoformat()

        events_result = service.events().list(
            calendarId="primary",
            q=query,
            timeMin=time_min,
            timeMax=time_max,
            singleEvents=True,
            orderBy="startTime",
            maxResults=5,
        ).execute()
        events = events_result.get("items", [])

        if not events:
            return f"[Google 캘린더 검색 결과] '{query}' 키워드와 관련된 캘린더 일정이 없습니다."

        formatted_events = []
        for event in events:
            summary = event.get("summary", "(제목 없음)")
            start = event.get("start", {}).get("dateTime") or event.get("start", {}).get("date", "")
            location = event.get("location", "장소 미기재")
            description = event.get("description", "메모 없음")

            formatted_events.append(
                f"- 일정명: {summary}\n"
                f"  일시: {start}\n"
                f"  장소: {location}\n"
                f"  장소/상세: {description}"
            )

        return f"[Google Calendar 실제 일정 조회 결과 ({len(formatted_events)}건)]\n" + "\n\n".join(formatted_events)
    except Exception as e:
        logger.error(f"Google Calendar API 직접 조회 실패: {e}")
        return f"[Google Calendar 조회 실패] 일정 조회 중 에러가 발생했습니다: {str(e)}"


tavily_tool = TavilySearch(max_results=3)
agent_tools = [tavily_tool, search_gmail_messages, search_google_calendar]


# =============================================================================
# 6. LLM 초기화 및 메시지 유틸리티 함수
# =============================================================================
def create_gemini_llm(temperature: float = 1.0, enable_grounding: bool = False):
    """안정적인 Gemini 모델 인스턴스를 생성한다."""
    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "EMPTY_API_KEY"
    model_name = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
    if model_name not in SUPPORTED_GEMINI_MODELS:
        model_name = "gemini-1.5-flash"

    kwargs: dict[str, Any] = {
        "model": model_name,
        "google_api_key": api_key,
        "temperature": temperature,
        "max_retries": 3,
    }
    if enable_grounding:
        kwargs["model_kwargs"] = {"google_search": True}
    return ChatGoogleGenerativeAI(**kwargs)


agent_llm = create_gemini_llm(temperature=0.3).bind_tools(agent_tools)
verifier_llm = create_gemini_llm(temperature=0.2, enable_grounding=True)


def get_message_text(message: Any) -> str:
    """메시지 객체(LangChain BaseMessage, dict, tuple)에서 문자열 텍스트만 추출한다."""
    if isinstance(message, tuple) and len(message) >= 2:
        return str(message[1])
    if isinstance(message, dict):
        content = message.get("content", "")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            return "\n".join(
                b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
        return str(content)
    if getattr(message, "text", None):
        return message.text
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
    return str(content)


def _is_user_message(msg: Any) -> bool:
    """메시지 객체가 사용자 입력 발화인지 판별한다."""
    if isinstance(msg, HumanMessage):
        return True
    if isinstance(msg, tuple) and len(msg) >= 2 and str(msg[0]).lower() in ("user", "human"):
        return True
    if isinstance(msg, dict) and str(msg.get("role", "")).lower() in ("user", "human"):
        return True
    if getattr(msg, "type", None) in ("user", "human") or getattr(msg, "role", None) in ("user", "human"):
        return True
    return False


def _extract_latest_user_query(messages: list[Any]) -> str:
    """대화 히스토리에서 가장 최근의 사용자 질문 텍스트를 역순 탐색해 반환한다."""
    if not messages:
        return ""
    for msg in reversed(messages):
        if _is_user_message(msg):
            return get_message_text(msg)
    return get_message_text(messages[-1])


def print_token_usage(result: Any, node_name: str) -> None:
    """노드별 소모 토큰 수치를 로그로 출력한다."""
    usage = None
    if hasattr(result, "usage_metadata") and result.usage_metadata:
        usage = result.usage_metadata
    elif hasattr(result, "response_metadata"):
        usage = result.response_metadata.get("token_usage") or result.response_metadata.get("usage_metadata")

    if usage:
        input_tokens = usage.get("input_tokens") or usage.get("prompt_tokens") or usage.get("prompt_token_count", 0)
        output_tokens = (
            usage.get("output_tokens")
            or usage.get("completion_tokens")
            or usage.get("candidates_token_count", 0)
        )
        total_tokens = usage.get("total_tokens") or usage.get("total_token_count", 0)
        logger.info(f"[{node_name} 토큰] 입력: {input_tokens} / 출력: {output_tokens} / 총합: {total_tokens}")


# =============================================================================
# 7. LangGraph 노드(Agent / Verifier) 정의
# =============================================================================
def agent_node(state: AgentState) -> dict[str, Any]:
    """[Agent Node] 약관 RAG 검색 결과를 주입받고 도구 호출 또는 초안 응답을 생성한다."""
    logger.info("agent_node 실행 (RAG 분석 및 도구 판단 중)")
    user_query = _extract_latest_user_query(state.get("messages", []))

    # 도구 호출 후 재진입 시 이미 조회한 rag_context를 재사용하여 중복 검색 방지
    context_text = state.get("rag_context", "")
    if not context_text and retriever and user_query:
        try:
            docs = retriever.invoke(user_query)
            context_text = "\n".join([d.page_content for d in docs])
        except Exception as rag_err:
            logger.warning(f"RAG 검색 중 오류 발생: {rag_err}")

    system_prompt = SystemMessage(
        content=(
            "너는 상해보험 및 이커머스 CS 전문 AI 에이전트야.\n"
            "복수 약관 참고 자료와 사용자 사고 내용을 바탕으로 지급사유, 면책사항, 필요서류를 안내해.\n"
            "약관이나 도구 결과에서 확인되지 않는 내용은 임의로 추측하지 말고 확인 불가 사실을 명시해.\n"
            "필요하다면 Tavily 웹 검색, Gmail 검색, 구글 캘린더 일정 검색 도구를 적극적으로 활용해.\n\n"
            f"[통합 보험 약관 참고 자료]:\n{context_text}"
        )
    )
    messages_to_send = [system_prompt, *state["messages"]]
    response = agent_llm.invoke(messages_to_send)
    print_token_usage(response, "Agent Node")

    return {
        "messages": [response],
        "rag_context": context_text,
        "draft_response": get_message_text(response),
    }


def verifier_node(state: AgentState) -> dict[str, Any]:
    """[Verifier Node] 에이전트 초안을 원본 질문 및 약관 문맥과 교차 검증해 최종 답변을 완성한다."""
    logger.info("verifier_node 실행 (교차 검증 중)")
    draft = state.get("draft_response", "")
    user_query = _extract_latest_user_query(state.get("messages", []))
    rag_context = state.get("rag_context", "약관 컨텍스트 없음")

    verifier_prompt = [
        SystemMessage(
            content=(
                "너는 상해보험 안내 전문 검증관이야.\n"
                "제시된 [사용자 질문]과 [약관 참고 자료]를 바탕으로 [안내 초안]의 사실 일치 여부를 교차 검증해.\n"
                "최신 규정 및 실시간 검색으로 팩트체크하여 약관에 위배되거나 오류가 있는 내용은 바로잡고 친절하게 정돈해줘."
            )
        ),
        HumanMessage(
            content=(
                f"[사용자 질문]:\n{user_query}\n\n"
                f"[약관 참고 자료]:\n{rag_context}\n\n"
                f"[안내 초안]:\n{draft}"
            )
        ),
    ]
    verified_response = verifier_llm.invoke(verifier_prompt)
    print_token_usage(verified_response, "Verifier Node")

    return {
        "messages": [verified_response],
        "verified_response": get_message_text(verified_response),
    }


# =============================================================================
# 8. MongoDB 연결 및 대화 턴 영구 저장 / 조회 함수
# =============================================================================
def init_mongodb_connection(
    candidate_roles: list[str] | None = None,
) -> CommonDatabase | None:
    """CommonDatabase를 통해 MongoDB 전용 연결을 초기화한다.

    - MariaDB 연결 없이(connect_mariadb=False) MongoDB(connect_mongodb=True)만 연결한다.
    - 후보 역할(AI_PLATFORM, STORY 등)을 순차 시도하며, 모두 실패 시 None을 반환해 인메모리 폴백을 보장한다.
    """
    roles = candidate_roles or ["AI_PLATFORM", "STORY", "COMMON", "AI", "STORY_PLATFORM"]
    for role in roles:
        try:
            mongo_db = CommonDatabase(
                database_role=role,
                connect_mariadb=False,
                connect_mongodb=True,
            )
            logger.info(f"CommonDatabase MongoDB 연결 성공 (database_role: '{role}')")
            return mongo_db
        except ValueError as val_err:
            logger.warning(f"MongoDB 역할 '{role}' 초기화 건너뜀: {val_err}")
        except Exception as exc:
            logger.warning(f"CommonDatabase MongoDB ({role}) 연결 예외 발생: {exc}")

    logger.warning("유효한 MongoDB 연결을 초기화하지 못해 로컬 인메모리 모드로 계속 진행합니다.")
    return None


def save_turn_to_mongodb(
    db_client: CommonDatabase | None,
    *,
    thread_id: str,
    user_query: str,
    assistant_response: str,
    draft_response: str = "",
    rag_context: str = "",
    collection_name: str = DEFAULT_MONGO_COLLECTION,
    metadata: dict[str, Any] | None = None,
) -> str | None:
    """에이전트 대화 1턴의 질문, 응답, RAG 컨텍스트를 MongoDB 컬렉션에 저장한다.

    Args:
        db_client: connect_mongodb=True로 초기화된 CommonDatabase 인스턴스
        thread_id: LangGraph 세션 스레드 식별자
        user_query: 사용자 원본 질문
        assistant_response: 검증 완료된 최종 답변(verified_response)
        draft_response: 검증 전 초안 답변(draft_response)
        rag_context: 검색된 약관 RAG 본문
        collection_name: 저장할 MongoDB 컬렉션 이름 (기본값: agent_conversation_logs)
        metadata: 모델명, 도구 사용 여부 등 추가 메타데이터

    Returns:
        삽입된 MongoDB 문서의 inserted_id 문자열 (미연결 또는 실패 시 None)
    """
    if db_client is None:
        logger.warning("MongoDB 클라이언트가 없어 대화 이력 저장을 건너뜁니다.")
        return None

    normalized_thread_id = str(thread_id).strip()
    if not normalized_thread_id:
        raise ValueError("thread_id must not be empty.")

    # MongoDB에 적재할 표준 문서 스키마 구성 (UTC ISO 및 datetime 병기)
    now_utc = datetime.now(timezone.utc)
    document: dict[str, Any] = {
        "thread_id": normalized_thread_id,
        "user_query": user_query,
        "draft_response": draft_response,
        "assistant_response": assistant_response,
        "rag_context": rag_context,
        "metadata": {
            "agent_type": "LangGraph_MongoDB_Memory_Agent",
            "model": os.getenv("GEMINI_MODEL", "gemini-1.5-flash"),
            **(metadata or {}),
        },
        "created_at": now_utc,
        "created_at_iso": now_utc.isoformat(),
    }

    try:
        insert_result = db_client.insert_one(collection_name, document)
        inserted_id = str(insert_result.inserted_id)
        logger.info(
            f"MongoDB 대화 이력 저장 완료 (collection='{collection_name}', thread_id='{normalized_thread_id}', id={inserted_id})"
        )
        return inserted_id
    except Exception as mongo_err:
        # 저장 실패가 메인 응답 흐름을 중단시키지 않도록 예외 격리
        logger.error(f"MongoDB 대화 이력 저장 실패: {mongo_err}")
        return None


def load_recent_turns_from_mongodb(
    db_client: CommonDatabase | None,
    *,
    thread_id: str,
    limit: int = 5,
    collection_name: str = DEFAULT_MONGO_COLLECTION,
) -> list[dict[str, Any]]:
    """특정 thread_id의 최근 대화 이력을 MongoDB에서 시간 역순으로 조회한다."""
    if db_client is None:
        return []
    try:
        return db_client.find(
            collection_name,
            filter_document={"thread_id": thread_id},
            sort=[("created_at", -1)],
            limit=limit,
        )
    except Exception as mongo_err:
        logger.error(f"MongoDB 대화 이력 조회 실패: {mongo_err}")
        return []


def invoke_and_persist(
    compiled_graph: Any,
    db_client: CommonDatabase | None,
    *,
    user_query: str,
    thread_id: str,
    collection_name: str = DEFAULT_MONGO_COLLECTION,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """LangGraph를 실행한 뒤 최종 응답과 컨텍스트를 MongoDB에 자동 저장하는 통합 헬퍼."""
    thread_config = {"configurable": {"thread_id": thread_id}}
    result = compiled_graph.invoke({"messages": [("user", user_query)]}, thread_config)

    final_answer = result.get("verified_response") or result.get("draft_response", "")
    inserted_id = save_turn_to_mongodb(
        db_client,
        thread_id=thread_id,
        user_query=user_query,
        assistant_response=final_answer,
        draft_response=result.get("draft_response", ""),
        rag_context=result.get("rag_context", ""),
        collection_name=collection_name,
        metadata=metadata,
    )
    result["mongo_inserted_id"] = inserted_id
    return result


# =============================================================================
# 9. LangGraph 빌드 및 MongoDB 전역 클라이언트 초기화
# =============================================================================
builder = StateGraph(AgentState)
builder.add_node("agent_node", agent_node)
builder.add_node("tools", ToolNode(agent_tools))
builder.add_node("verifier", verifier_node)

builder.add_edge(START, "agent_node")
builder.add_conditional_edges(
    "agent_node",
    tools_condition,
    {
        "tools": "tools",
        "__end__": "verifier",
    },
)
builder.add_edge("tools", "agent_node")
builder.add_edge("verifier", END)

# CommonDatabase MongoDB 전용 연결 및 그래프 컴파일
db = init_mongodb_connection()
memory_saver = MemorySaver()
graph = builder.compile(checkpointer=memory_saver)


# =============================================================================
# 10. 단독 실행 진입점 (__main__)
# =============================================================================
if __name__ == "__main__":
    try:
        if db:
            try:
                if db.ping_mongodb():
                    logger.info("MongoDB 핑 테스트 통과! MongoDB가 정상 작동 중입니다.")
            except Exception as ping_err:
                logger.error(f"MongoDB 핑 테스트 실패: {ping_err}")

        session_thread_id = "mongodb-session-luckyboys"

        # 첫 번째 대화: 사고 접수 및 지메일 조회 + MongoDB 저장
        query1 = "운동하다가 계단에서 넘어져 발목 골절이 발생했어. 내 지메일 접수 내역 확인해줘."
        print(f"\n질문 1: {query1}\n" + "=" * 60)
        result1 = invoke_and_persist(
            graph,
            db,
            user_query=query1,
            thread_id=session_thread_id,
            metadata={"turn": 1},
        )
        print("\n[답변 1]:\n", result1.get("verified_response", ""))
        print("[MongoDB 저장 ID 1]:", result1.get("mongo_inserted_id"))

        # 두 번째 대화: 이전 맥락 유지 후 구글 캘린더 일정 연동 및 청구 서류 안내 + MongoDB 저장
        query2 = "아까 말한 그 건에 대해 구글 캘린더 일정까지 추가로 확인해서 상해보험 청구 서류 알려줘."
        print(f"\n질문 2: {query2}\n" + "=" * 60)
        result2 = invoke_and_persist(
            graph,
            db,
            user_query=query2,
            thread_id=session_thread_id,
            metadata={"turn": 2},
        )
        print("\n[답변 2]:\n", result2.get("verified_response", ""))
        print("[MongoDB 저장 ID 2]:", result2.get("mongo_inserted_id"))

        # MongoDB에 적재된 최근 대화 이력 확인
        recent_logs = load_recent_turns_from_mongodb(db, thread_id=session_thread_id, limit=2)
        print(f"\n[MongoDB 저장 건수 확인]: {len(recent_logs)}건")
    finally:
        # 실행 중 예외가 발생하더라도 MongoDB 커넥션 리소스를 안전하게 해제
        if db:
            try:
                db.close()
                logger.info("CommonDatabase MongoDB 리소스 해제 완료.")
            except Exception as close_err:
                logger.error(f"MongoDB 연결 해제 중 오류 발생: {close_err}")
