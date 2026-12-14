"""MariaMongoWriteService.update_mongodb_document 테스트 (2026-12-14). 실제 DB 접속 없음.

배경
    기존 서비스는 insert_mongodb_document 만 있어 이미 저장된 MongoDB 문서를 수정할 수 없었다.
    채점 문서(stock_korea_daily_score)에 20·60거래일 뒤 사후 판정(verdict_json)을 덧붙이려면
    수정 경로가 필요해 추가했다.

검증 범위
- 잘못된 입력 거부: 비활성 컨텍스트, 빈 set_fields, 대상 문서 없음, 기대 건수 불일치
- 정상 수정과 보상 복원: 원본 값 되돌리기 + 새로 생긴 키 삭제
- 삽입과 수정이 섞였을 때 보상 순서

가짜 DB 로 동작을 검증한다. MariaDB·MongoDB 에 접속하지 않는다.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from common.database import MariaMongoWriteService  # noqa: E402


class FakeUpdateResult:
    """pymongo UpdateResult 중 서비스가 쓰는 matched_count 만 흉내낸다."""

    def __init__(self, matched_count: int) -> None:
        self.matched_count = matched_count


class FakeInsertResult:
    """pymongo InsertOneResult 중 inserted_id 만 흉내낸다."""

    def __init__(self, inserted_id) -> None:
        self.inserted_id = inserted_id


class FakeMongo:
    """컬렉션을 dict 로 들고 있는 가짜 MongoDB. 호출 순서를 calls 에 기록한다."""

    def __init__(self, documents: dict[str, list[dict]] | None = None) -> None:
        self.documents = documents or {}
        self.calls: list[tuple] = []

    def find_one(self, collection_name, filter_document=None, projection=None):
        self.calls.append(("find_one", collection_name, dict(filter_document or {})))
        for doc in self.documents.get(collection_name, []):
            if all(doc.get(k) == v for k, v in (filter_document or {}).items()):
                return dict(doc)          # 복사본을 돌려준다(원본 보호)
        return None

    def update_one(self, collection_name, filter_document, update_document, *, upsert=False):
        self.calls.append(("update_one", collection_name,
                           dict(filter_document), dict(update_document)))
        matched = 0
        for doc in self.documents.get(collection_name, []):
            if all(doc.get(k) == v for k, v in dict(filter_document).items()):
                matched = 1
                for k, v in dict(update_document).get("$set", {}).items():
                    doc[k] = v
                for k in dict(update_document).get("$unset", {}):
                    doc.pop(k, None)
                break
        return FakeUpdateResult(matched)

    def insert_one(self, collection_name, document):
        self.calls.append(("insert_one", collection_name, dict(document)))
        self.documents.setdefault(collection_name, []).append(dict(document))
        return FakeInsertResult(document.get("_id", "generated"))

    def delete_one(self, collection_name, filter_document):
        self.calls.append(("delete_one", collection_name, dict(filter_document)))
        rows = self.documents.get(collection_name, [])
        for i, doc in enumerate(rows):
            if all(doc.get(k) == v for k, v in dict(filter_document).items()):
                rows.pop(i)
                break


class FakeMaria:
    """begin/commit/rollback 호출만 기록하는 가짜 MariaDB."""

    def __init__(self, fail_on_commit: bool = False) -> None:
        self.fail_on_commit = fail_on_commit
        self.calls: list[str] = []

    def begin(self):
        self.calls.append("begin")

    def commit(self):
        self.calls.append("commit")
        if self.fail_on_commit:
            raise RuntimeError("commit 실패 시뮬레이션")

    def rollback(self):
        self.calls.append("rollback")

    def execute(self, sql_text, parameters=()):
        self.calls.append("execute")
        return 1


def make_doc():
    """채점 문서 1건을 흉내낸다. verdict_json 은 아직 없다(채점 시점 상태)."""
    return {"_id": "2026-12-07", "pass_line": 70, "scored": 20}


# ---------------------------------------------------------------------------
# 잘못된 입력 거부
# ---------------------------------------------------------------------------

def test_update_requires_active_context():
    """컨텍스트 밖에서 호출하면 거부해야 한다(트랜잭션 보호)."""
    service = MariaMongoWriteService(FakeMaria(), FakeMongo())
    with pytest.raises(RuntimeError):
        service.update_mongodb_document(
            collection_name="c", filter_document={"_id": "x"}, set_fields={"a": 1})


def test_update_rejects_empty_set_fields():
    """바꿀 내용이 없으면 거부한다. 빈 $set 은 pymongo 에서도 오류다."""
    mongo = FakeMongo({"c": [make_doc()]})
    with MariaMongoWriteService(FakeMaria(), mongo) as service:
        with pytest.raises(ValueError):
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "2026-12-07"}, set_fields={})


def test_update_raises_when_document_missing():
    """대상 문서가 없으면 되돌릴 근거가 없으므로 수정하지 않고 실패한다."""
    mongo = FakeMongo({"c": []})
    with pytest.raises(RuntimeError):
        with MariaMongoWriteService(FakeMaria(), mongo) as service:
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "없음"}, set_fields={"a": 1})
    assert not any(call[0] == "update_one" for call in mongo.calls)   # 수정 시도조차 없어야 한다


def test_update_allows_missing_document_when_expectation_relaxed():
    """기대 건수를 0 또는 None 으로 두면 대상이 없어도 0 을 돌려준다."""
    mongo = FakeMongo({"c": []})
    with MariaMongoWriteService(FakeMaria(), mongo) as service:
        assert service.update_mongodb_document(
            collection_name="c", filter_document={"_id": "없음"},
            set_fields={"a": 1}, expected_matched_count=0) == 0


# ---------------------------------------------------------------------------
# 정상 수정
# ---------------------------------------------------------------------------

def test_update_sets_fields_and_commits():
    """정상 경로: 필드가 반영되고 MariaDB 가 커밋된다."""
    mongo = FakeMongo({"c": [make_doc()]})
    maria = FakeMaria()
    with MariaMongoWriteService(maria, mongo) as service:
        matched = service.update_mongodb_document(
            collection_name="c", filter_document={"_id": "2026-12-07"},
            set_fields={"verdict_json": {"d20": {"verdict": "HELPED"}}, "pass_line": 75})
    assert matched == 1
    assert mongo.documents["c"][0]["verdict_json"] == {"d20": {"verdict": "HELPED"}}
    assert mongo.documents["c"][0]["pass_line"] == 75
    assert maria.calls == ["begin", "commit"]


# ---------------------------------------------------------------------------
# 보상 복원
# ---------------------------------------------------------------------------

def test_update_is_restored_when_maria_commit_fails():
    """MariaDB 커밋이 실패하면 수정 이전 상태로 정확히 되돌아가야 한다.

    - 원본에 있던 키(pass_line)는 원래 값으로 복원
    - 원본에 없던 키(verdict_json)는 삭제
    - 건드리지 않은 키(scored)는 그대로
    """
    mongo = FakeMongo({"c": [make_doc()]})
    maria = FakeMaria(fail_on_commit=True)
    with pytest.raises(RuntimeError):
        with MariaMongoWriteService(maria, mongo) as service:
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "2026-12-07"},
                set_fields={"verdict_json": {"d20": {}}, "pass_line": 75})
    doc = mongo.documents["c"][0]
    assert "verdict_json" not in doc        # 새로 생긴 키는 지워졌다
    assert doc["pass_line"] == 70           # 원래 값으로 돌아왔다
    assert doc["scored"] == 20              # 손대지 않은 키는 보존
    assert maria.calls == ["begin", "commit", "rollback"]


def test_update_is_restored_when_body_raises():
    """컨텍스트 안에서 예외가 나도 수정분이 복원돼야 한다."""
    mongo = FakeMongo({"c": [make_doc()]})
    with pytest.raises(ValueError):
        with MariaMongoWriteService(FakeMaria(), mongo) as service:
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "2026-12-07"},
                set_fields={"verdict_json": {"d20": {}}})
            raise ValueError("업무 로직 실패 시뮬레이션")
    assert "verdict_json" not in mongo.documents["c"][0]


def test_insert_then_update_compensation_removes_document():
    """같은 문서를 삽입한 뒤 수정했다면 보상 후 문서 자체가 사라져야 한다."""
    mongo = FakeMongo({"c": []})
    with pytest.raises(ValueError):
        with MariaMongoWriteService(FakeMaria(), mongo) as service:
            service.insert_mongodb_document(
                collection_name="c", document={"_id": "새문서", "a": 1})
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "새문서"}, set_fields={"a": 2})
            raise ValueError("실패 시뮬레이션")
    assert mongo.documents["c"] == []


def test_compensation_journal_is_cleared():
    """보상 후 기록이 비워져 다음 컨텍스트에 영향을 주지 않아야 한다."""
    mongo = FakeMongo({"c": [make_doc()]})
    service = MariaMongoWriteService(FakeMaria(fail_on_commit=True), mongo)
    with pytest.raises(RuntimeError):
        with service:
            service.update_mongodb_document(
                collection_name="c", filter_document={"_id": "2026-12-07"},
                set_fields={"verdict_json": {}})
    assert service._updated_mongodb_documents == []
    assert service._inserted_mongodb_documents == []
