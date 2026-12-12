"""FastAPI/LangGraph/LangGraph_MongoDB_Memory_Agent.py 전용 단위 및 단독 실행 테스트.

검증 범위:
1. 단독 실행(PYTHONPATH 미지정) 환경에서 ModuleNotFoundError 없이 common 패키지를 인식하는지 검증
2. MongoDB 연결 성공·역할 폴백·연결 실패 시 인메모리 폴백 동작 검증
3. save_turn_to_mongodb()의 문서 스키마(thread_id, user_query, assistant_response, rag_context, metadata, created_at) 검증
4. load_recent_turns_from_mongodb()의 필터·정렬·건수 제한 호출 검증
5. invoke_and_persist()의 그래프 실행 및 MongoDB 자동 저장 연동 검증
6. 외부 API(Gemini, Tavily, Gmail, Calendar) 및 DB 예외 격리 검증
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import types
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool

# 프로젝트 루트(/data/vm_project) 및 테스트 대상 모듈 경로 정의
ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "FastAPI/LangGraph/LangGraph_MongoDB_Memory_Agent.py"

_SEQ = count()
# 테스트별로 허용할 CommonDatabase 역할명 (None이면 모든 역할 연결 실패 시뮬레이션)
ALLOWED_MONGO_ROLE: dict[str, str | None] = {"role": None}


class FakeLLM:
    """ChatGoogleGenerativeAI 대역: 호출 인자와 입력 메시지를 기록하고 고정 응답을 반환한다."""

    created: list[dict] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls: list = []
        FakeLLM.created.append(kwargs)

    def bind_tools(self, tools):
        """도구 바인딩을 흉내 내며 자기 자신을 반환한다."""
        self.tools = tools
        return self

    def invoke(self, messages):
        """전달받은 메시지를 기록하고 고정 AIMessage를 반환한다."""
        self.calls.append(messages)
        return AIMessage(
            content="MongoDB 검증 완료 답변",
            usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        )


class FakeMongoDatabase:
    """CommonDatabase MongoDB 대역: 인메모리 리스트에 문서를 적재하고 조회한다."""

    instances: list["FakeMongoDatabase"] = []

    def __init__(self, database_role: str, connect_mariadb: bool = False, connect_mongodb: bool = True):
        # MongoDB 전용 에이전트이므로 connect_mariadb=False, connect_mongodb=True 계약을 검증
        assert connect_mariadb is False, "MongoDB 에이전트는 MariaDB를 연결하지 않아야 합니다."
        assert connect_mongodb is True, "MongoDB 에이전트는 connect_mongodb=True로 초기화해야 합니다."

        if database_role != ALLOWED_MONGO_ROLE["role"]:
            raise ValueError(f"unknown role {database_role}")

        self.role = database_role
        self.collections: dict[str, list[dict]] = {}
        self.find_calls: list[dict] = []
        self.raise_on_insert = False
        self.raise_on_find = False
        self.closed = False
        FakeMongoDatabase.instances.append(self)

    def ping_mongodb(self) -> bool:
        """MongoDB 헬스 체크 성공 응답."""
        return True

    def insert_one(self, collection_name: str, document: dict):
        """대상 컬렉션에 문서를 복사 저장하고 inserted_id를 가진 결과 객체를 반환한다."""
        if self.raise_on_insert:
            raise RuntimeError("simulated mongo insert failure")
        bucket = self.collections.setdefault(collection_name, [])
        inserted_id = f"oid_{len(bucket) + 1}"
        stored_doc = {"_id": inserted_id, **dict(document)}
        bucket.append(stored_doc)
        return SimpleNamespace(inserted_id=inserted_id)

    def find(
        self,
        collection_name: str,
        filter_document: dict | None = None,
        projection: dict | None = None,
        *,
        limit: int | None = None,
        sort: list[tuple[str, int]] | None = None,
    ) -> list[dict]:
        """필터·정렬·제한 인자를 기록하고 일치하는 저장 문서를 반환한다."""
        if self.raise_on_find:
            raise RuntimeError("simulated mongo find failure")
        self.find_calls.append(
            {
                "collection_name": collection_name,
                "filter_document": filter_document,
                "limit": limit,
                "sort": sort,
            }
        )
        docs = list(self.collections.get(collection_name, []))
        if filter_document:
            docs = [
                d for d in docs if all(d.get(k) == v for k, v in filter_document.items())
            ]
        if sort:
            for field, direction in reversed(sort):
                docs.sort(key=lambda item: item.get(field), reverse=(direction < 0))
        if limit is not None:
            docs = docs[:limit]
        return docs

    def close(self) -> None:
        """커넥션 종료 상태를 기록한다."""
        self.closed = True


def _install_fakes(monkeypatch) -> None:
    """외부 과금 API(Gemini, Tavily)와 실제 DB 연결을 차단하기 위한 가짜 모듈을 sys.modules에 주입한다."""
    genai = types.ModuleType("langchain_google_genai")
    genai.ChatGoogleGenerativeAI = FakeLLM
    genai.GoogleGenerativeAIEmbeddings = lambda **kw: object()
    monkeypatch.setitem(sys.modules, "langchain_google_genai", genai)

    tavily = types.ModuleType("langchain_tavily")

    def tavily_search_factory(max_results: int = 3):
        @tool
        def tavily_search(query: str) -> str:
            """가짜 웹 검색 도구."""
            return f"web:{query}"

        return tavily_search

    tavily.TavilySearch = tavily_search_factory
    monkeypatch.setitem(sys.modules, "langchain_tavily", tavily)

    for mod_name in (
        "langchain_community",
        "langchain_community.document_loaders",
        "langchain_community.vectorstores",
    ):
        monkeypatch.setitem(sys.modules, mod_name, types.ModuleType(mod_name))

    sys.modules["langchain_community.document_loaders"].PyMuPDFLoader = (
        lambda path: SimpleNamespace(load=lambda: [])
    )
    sys.modules["langchain_community.vectorstores"].FAISS = SimpleNamespace(
        from_documents=lambda *a, **k: None
    )

    splitters = types.ModuleType("langchain_text_splitters")
    splitters.RecursiveCharacterTextSplitter = (
        lambda **kw: SimpleNamespace(split_documents=lambda docs: docs)
    )
    monkeypatch.setitem(sys.modules, "langchain_text_splitters", splitters)

    database_mod = types.ModuleType("common.database")
    database_mod.CommonDatabase = FakeMongoDatabase
    monkeypatch.setitem(sys.modules, "common.database", database_mod)


def load_mongo_agent(monkeypatch):
    """가짜 모듈을 등록한 뒤 대상 MongoDB 에이전트 소스를 격리된 모듈명으로 동적 로드한다."""
    _install_fakes(monkeypatch)
    FakeLLM.created = []
    FakeMongoDatabase.instances = []
    mod_name = f"mongodb_memory_agent_under_test_{next(_SEQ)}"
    spec = importlib.util.spec_from_file_location(mod_name, TARGET)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, mod_name, module)
    spec.loader.exec_module(module)
    return module


# =============================================================================
# 1. 단독 실행 경로 해석(sys.path) 검증 테스트
# =============================================================================
def test_standalone_execution_resolves_project_root_without_pythonpath():
    """PYTHONPATH 없이 /tmp에서 단독 프로세스로 실행해도 common 패키지를 정상 임포트해야 한다."""
    # 서브프로세스 임포트 시 실제 PDF 임베딩·LLM SDK 네트워크 호출이 일어나지 않도록 더미 모듈 주입
    probe_code = "\n".join(
        [
            "import importlib.util, sys, types",
            "db_mod = types.ModuleType('common.database')",
            "db_mod.CommonDatabase = lambda *a, **kw: (_ for _ in ()).throw(ValueError('skip_db'))",
            "sys.modules['common.database'] = db_mod",
            "genai_mod = types.ModuleType('langchain_google_genai')",
            "class _DummyLLM:",
            "    def __init__(self, **kw): pass",
            "    def bind_tools(self, tools): return self",
            "genai_mod.ChatGoogleGenerativeAI = _DummyLLM",
            "genai_mod.GoogleGenerativeAIEmbeddings = lambda **kw: (_ for _ in ()).throw(RuntimeError('skip_embed'))",
            "sys.modules['langchain_google_genai'] = genai_mod",
            f"spec = importlib.util.spec_from_file_location('standalone_mongo_agent', r'{TARGET}')",
            "mod = importlib.util.module_from_spec(spec)",
            "spec.loader.exec_module(mod)",
        ]
    )

    completed = subprocess.run(
        [sys.executable, "-c", probe_code],
        cwd="/tmp",
        env={"PATH": ""},
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert completed.returncode == 0, (
        f"단독 실행 환경에서 임포트 실패 (returncode={completed.returncode}):\n"
        f"{completed.stderr}"
    )


# =============================================================================
# 2. MongoDB 연결 및 폴백 동작 테스트
# =============================================================================
def test_import_without_mongodb_falls_back_to_in_memory(monkeypatch):
    """모든 MongoDB 역할 연결이 실패하면 db=None이고 그래프는 인메모리 체크포인터로 컴파일된다."""
    ALLOWED_MONGO_ROLE["role"] = None
    agent = load_mongo_agent(monkeypatch)
    assert agent.db is None
    assert agent.graph is not None


def test_mongodb_role_fallback_selects_available_role(monkeypatch):
    """선행 역할이 실패하더라도 후보 목록의 다음 유효 역할(STORY)로 MongoDB에 연결한다."""
    ALLOWED_MONGO_ROLE["role"] = "STORY"
    agent = load_mongo_agent(monkeypatch)
    assert agent.db is not None
    assert agent.db.role == "STORY"


# =============================================================================
# 3. MongoDB 대화 이력 저장 및 조회(CRUD) 테스트
# =============================================================================
def test_save_turn_to_mongodb_inserts_expected_document(monkeypatch):
    """save_turn_to_mongodb()가 질문·답변·RAG 문맥·메타데이터를 표준 스키마로 저장한다."""
    ALLOWED_MONGO_ROLE["role"] = "AI_PLATFORM"
    agent = load_mongo_agent(monkeypatch)

    inserted_id = agent.save_turn_to_mongodb(
        agent.db,
        thread_id="thread-mongo-001",
        user_query="발목 골절 보험금 청구 서류 알려줘",
        assistant_response="진단서, 진료비 영수증, 입퇴원확인서가 필요합니다.",
        draft_response="초안 답변",
        rag_context="상해보험 약관 제12조(골절진단비)",
        metadata={"turn": 1, "source": "unit_test"},
    )

    assert inserted_id == "oid_1"
    saved_docs = agent.db.collections[agent.DEFAULT_MONGO_COLLECTION]
    assert len(saved_docs) == 1

    doc = saved_docs[0]
    assert doc["thread_id"] == "thread-mongo-001"
    assert doc["user_query"] == "발목 골절 보험금 청구 서류 알려줘"
    assert doc["assistant_response"] == "진단서, 진료비 영수증, 입퇴원확인서가 필요합니다."
    assert doc["draft_response"] == "초안 답변"
    assert doc["rag_context"] == "상해보험 약관 제12조(골절진단비)"
    assert doc["metadata"]["turn"] == 1
    assert doc["metadata"]["source"] == "unit_test"
    assert doc["created_at"] is not None
    assert isinstance(doc["created_at_iso"], str)


def test_save_turn_to_mongodb_handles_missing_client_and_errors_safely(monkeypatch):
    """db_client가 None이거나 insert_one 예외가 발생해도 예외를 전파하지 않고 None을 반환한다."""
    ALLOWED_MONGO_ROLE["role"] = "AI_PLATFORM"
    agent = load_mongo_agent(monkeypatch)

    # 1) db_client가 None인 경우
    assert (
        agent.save_turn_to_mongodb(
            None,
            thread_id="thread-none",
            user_query="질문",
            assistant_response="답변",
        )
        is None
    )

    # 2) 빈 thread_id 검증
    with pytest.raises(ValueError, match="thread_id"):
        agent.save_turn_to_mongodb(
            agent.db,
            thread_id="   ",
            user_query="질문",
            assistant_response="답변",
        )

    # 3) MongoDB 내부 쓰기 오류 발생 시 예외 격리
    agent.db.raise_on_insert = True
    assert (
        agent.save_turn_to_mongodb(
            agent.db,
            thread_id="thread-err",
            user_query="질문",
            assistant_response="답변",
        )
        is None
    )


def test_load_recent_turns_from_mongodb_filters_and_sorts(monkeypatch):
    """load_recent_turns_from_mongodb()가 thread_id 필터와 최신순 정렬로 이력을 조회한다."""
    ALLOWED_MONGO_ROLE["role"] = "AI_PLATFORM"
    agent = load_mongo_agent(monkeypatch)

    agent.save_turn_to_mongodb(
        agent.db,
        thread_id="thread-A",
        user_query="첫 번째 질문",
        assistant_response="첫 번째 답변",
    )
    agent.save_turn_to_mongodb(
        agent.db,
        thread_id="thread-B",
        user_query="다른 세션 질문",
        assistant_response="다른 세션 답변",
    )
    agent.save_turn_to_mongodb(
        agent.db,
        thread_id="thread-A",
        user_query="두 번째 질문",
        assistant_response="두 번째 답변",
    )

    turns = agent.load_recent_turns_from_mongodb(agent.db, thread_id="thread-A", limit=5)
    assert len(turns) == 2
    assert turns[0]["user_query"] == "두 번째 질문"
    assert turns[1]["user_query"] == "첫 번째 질문"
    assert agent.db.find_calls[-1]["sort"] == [("created_at", -1)]


def test_invoke_and_persist_executes_graph_and_saves_to_mongodb(monkeypatch):
    """invoke_and_persist()가 그래프를 실행하고 검증된 최종 응답을 MongoDB에 자동 기록한다."""
    ALLOWED_MONGO_ROLE["role"] = "AI_PLATFORM"
    agent = load_mongo_agent(monkeypatch)

    result = agent.invoke_and_persist(
        agent.graph,
        agent.db,
        user_query="상해 입원 일당 청구 조건 알려줘",
        thread_id="thread-e2e-001",
        metadata={"channel": "pytest"},
    )

    assert result["verified_response"] == "MongoDB 검증 완료 답변"
    assert result["mongo_inserted_id"] == "oid_1"

    stored = agent.db.collections[agent.DEFAULT_MONGO_COLLECTION]
    assert len(stored) == 1
    assert stored[0]["thread_id"] == "thread-e2e-001"
    assert stored[0]["assistant_response"] == "MongoDB 검증 완료 답변"
    assert stored[0]["metadata"]["channel"] == "pytest"


# =============================================================================
# 4. RAG 쿼리 추출 및 도구 안내 동작 회귀 테스트
# =============================================================================
def test_rag_query_uses_latest_user_question_after_tool_call(monkeypatch):
    """도구 호출 직후 agent_node 재진입 시 도구 출력이 아닌 최근 사용자 질문으로 RAG를 조회한다."""
    ALLOWED_MONGO_ROLE["role"] = None
    agent = load_mongo_agent(monkeypatch)

    seen_queries: list[str] = []
    agent.retriever = SimpleNamespace(invoke=lambda q: seen_queries.append(q) or [])

    state = {
        "messages": [
            HumanMessage(content="무릎 연골 파열 수술비 특약 보장 여부"),
            AIMessage(
                content="",
                tool_calls=[{"name": "search_gmail_messages", "args": {"query": "무릎"}, "id": "call_1"}],
            ),
            ToolMessage(content="[Gmail 연동 안내] 시뮬레이션 결과", tool_call_id="call_1"),
        ]
    }
    agent.agent_node(state)
    assert seen_queries == ["무릎 연골 파열 수술비 특약 보장 여부"]


def test_gmail_and_calendar_without_credentials_return_simulation_guide(monkeypatch):
    """구글 OAuth 인증 파일이 없으면 예외 대신 안내 문구와 질의 키워드를 포함한 문자열을 반환한다."""
    ALLOWED_MONGO_ROLE["role"] = None
    agent = load_mongo_agent(monkeypatch)
    monkeypatch.setattr(agent, "_get_google_credentials", lambda: None)

    gmail_out = agent.search_gmail_messages.invoke({"query": "발목"})
    calendar_out = agent.search_google_calendar.invoke({"query": "정형외과"})

    assert "Gmail 연동 안내" in gmail_out and "발목" in gmail_out
    assert "Google Calendar 연동 안내" in calendar_out and "정형외과" in calendar_out


# =============================================================================
# 5. 환경변수 로드(/etc/sps-harness/secrets.env 폴백) 및 모델명 정규화 검증
# =============================================================================
def test_load_env_reads_secrets_env_and_normalizes_invalid_gemini_model(monkeypatch, tmp_path):
    """/etc/sps-harness/secrets.env 등 대체 환경변수 파일에서 키를 읽고 잘못된 모델명을 안전하게 보정한다."""
    ALLOWED_MONGO_ROLE["role"] = None
    agent = load_mongo_agent(monkeypatch)

    secrets_file = tmp_path / "secrets.env"
    secrets_file.write_text('GOOGLE_API_KEY="AIzaSyTestSecretEnvKey123"\nGEMINI_MODEL="gemini-3.8-flash"\n', encoding="utf-8")

    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)

    assert hasattr(agent, "load_runtime_environment"), "load_runtime_environment() 헬퍼가 정의되어야 합니다."
    agent.load_runtime_environment(extra_env_paths=[secrets_file])

    assert agent.os.getenv("GOOGLE_API_KEY") == "AIzaSyTestSecretEnvKey123"
    assert "GEMINI_API_KEY" not in agent.os.environ

    captured_kwargs = {}

    def _fake_chat_cls(**kwargs):
        captured_kwargs.update(kwargs)
        return SimpleNamespace(bind_tools=lambda tools: "bound_llm")

    monkeypatch.setattr(agent, "ChatGoogleGenerativeAI", _fake_chat_cls)
    llm = agent.create_gemini_llm(temperature=0.3)
    assert llm is not None
    assert captured_kwargs["google_api_key"] == "AIzaSyTestSecretEnvKey123"
    assert captured_kwargs["model"] != "gemini-3.8-flash"
    assert captured_kwargs["model"].startswith("gemini-")
