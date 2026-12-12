"""config.MONGO_URI 조합 테스트 (2026-11-22, LuckyBoys 선택 B).

[문제(재현 대상)]
  .env에는 MONGODB_HOST/PORT/USER/PASSWORD만 있고 MONGO_URI가 없다.
  config.MONGO_URI는 MONGO_URI 환경변수만 보고, 없으면 인증 없는 고정 주소로 떨어졌다
  → config.MONGO_URI를 쓰는 이메일 RAG 에이전트(LangGraph_email_RAG_Agent*.py)가 .env의 포트·계정을 못 쓴다.

[고친 뒤 계약] config.build_mongo_uri(env)
  1) env에 MONGO_URI가 있으면 그대로 쓴다(명시 값 우선, 기존 동작 유지).
  2) 없으면 MONGODB_HOST·MONGODB_PORT·MONGODB_USER·MONGODB_PASSWORD로 조합한다
     (계정·비밀번호는 URL 인코딩, 포트가 없으면 37017).
  3) 계정 정보가 없으면 인증 없이 host:port.
  4) 아무 값도 없으면 LuckyBoys가 정한 기본값 mongodb://127.0.0.1:37017.
비밀값은 테스트용 가짜 값만 쓴다.
"""
import config


def test_builds_uri_from_mongodb_env_values():
    """재현: MONGO_URI 없이 MONGODB_* 값만 있으면 그 값으로 조합해야 한다."""
    env = {"MONGODB_HOST": "127.0.0.1", "MONGODB_PORT": "37017",
           "MONGODB_USER": "tester", "MONGODB_PASSWORD": "p@ss:word"}
    assert config.build_mongo_uri(env) == "mongodb://tester:p%40ss%3Aword@127.0.0.1:37017/"


def test_explicit_mongo_uri_wins():
    """명시한 MONGO_URI가 있으면 MONGODB_* 값보다 우선한다(기존 동작 유지)."""
    env = {"MONGO_URI": "mongodb://example:1234", "MONGODB_HOST": "127.0.0.1", "MONGODB_PORT": "37017"}
    assert config.build_mongo_uri(env) == "mongodb://example:1234"


def test_host_without_credentials_has_no_auth():
    """계정 정보가 없으면 인증 없이 host:port만 쓴다(포트 생략 시 37017)."""
    assert config.build_mongo_uri({"MONGODB_HOST": "10.0.0.5"}) == "mongodb://10.0.0.5:37017"


def test_empty_env_falls_back_to_default():
    """잘못된/빈 입력: 값이 전혀 없거나 빈 문자열뿐이면 기본값 37017 주소."""
    assert config.build_mongo_uri({}) == "mongodb://127.0.0.1:37017"
    assert config.build_mongo_uri({"MONGO_URI": "  ", "MONGODB_HOST": ""}) == "mongodb://127.0.0.1:37017"


def test_module_value_uses_builder(monkeypatch):
    """config.MONGO_URI 상수도 같은 규칙으로 만들어진다.

    2026-11-22 수정: 다른 테스트(test_mongodb_rename_tools.py)가 MONGODB_PORT=27017로 바꾼 뒤 config를
    다시 읽으면 상수가 그 값으로 남아, '현재 os.environ'과 비교하면 실행 순서에 따라 결과가 달라졌다.
    → 환경을 이 테스트 안에서만 정해 config를 다시 읽고 확인한 뒤, 원래 환경으로 되돌려 다시 읽는다.
    """
    import importlib
    with monkeypatch.context() as patched:
        patched.delenv("MONGO_URI", raising=False)
        for name, value in {"MONGODB_HOST": "127.0.0.1", "MONGODB_PORT": "37017",
                            "MONGODB_USER": "tester", "MONGODB_PASSWORD": "secret"}.items():
            patched.setenv(name, value)
        importlib.reload(config)
        assert config.MONGO_URI == "mongodb://tester:secret@127.0.0.1:37017/"
    importlib.reload(config)  # 테스트용 환경을 지운 뒤 원래 환경 기준으로 상수를 복원
