# =============================================================================
# File Name   : common/database.py
# Purpose     : SPDF Common Database Framework
# Author      : PARK HEAKYU
# Created     : 2026-06-27
# Updated     : 2026-07-26
# Description : MariaDB와 MongoDB 연결, Transaction, CRUD를 공통으로 관리한다.
# =============================================================================
# CHANGE HISTORY
# =============================================================================
# 20260627 | SYSTEM | CommonDatabase를 생성했고, MariaDB 연결과 조회 기능을 지원했음
# 20260707 | SYSTEM | database_role 기반 연결과 Transaction 기능을 추가했음
# 20260726 | OpenAI | MongoDB 연결과 CRUD를 통합해 SPDF Database Framework로 승격했음
# 20260830 | CODEX | MariaMongoWriteService commit 실패 시 MongoDB 보상 rollback을 보장했음
# 20260830 | OpenAI | STORY 역할이 SPS_REPOSITORY_* 공통 연결정보를 후순위로 재사용하도록 보완했음
# 20261009 | CODEX | MCM Level 3 클래스에서 문서별 Level 4 식별자를 예약하는 공통 함수를 추가했음
# =============================================================================

from __future__ import annotations

import os
from urllib.parse import quote_plus
from typing import Any, Iterable, Mapping, Sequence

import pymysql
from dotenv import load_dotenv
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database as MongoDatabase
from common.common_function import normalize_required_text
from core.database.database_manager import DatabaseManager
from pymongo.results import (
    DeleteResult,
    InsertManyResult,
    InsertOneResult,
    UpdateResult,
)


class CommonDatabase:
    """MariaDB와 MongoDB의 공통 접근 지점을 제공한다."""

    _ROLE_PREFIX_MAP = {
        "COMMON": "COMMON",
        "STORY": "STORY_PLATFORM",
        "STORY_PLATFORM": "STORY_PLATFORM",
        "AI": "AI_PLATFORM",
        "AI_PLATFORM": "AI_PLATFORM",
        "HEALTH": "HEALTH_COMPANION",
        "HEALTH_COMPANION": "HEALTH_COMPANION",
        "BUSAN": "BUSAN_CARE",
        "BUSAN_CARE": "BUSAN_CARE",
        "KDT": "KDT_CARE",
        "KDT_CARE": "KDT_CARE",
    }

    def __init__(
        self,
        database_role: str = "STORY_PLATFORM",
        *,
        connect_mariadb: bool = True,
        connect_mongodb: bool = False,
    ) -> None:
        load_dotenv()

        self.database_role = self._normalize_database_role(database_role)
        self._environment_prefix = self._ROLE_PREFIX_MAP[self.database_role]

        self.config = self._load_mariadb_config() if connect_mariadb else {}
        self.database_name = self.config.get("database")
        self.connection = None

        self._mongodb_config: dict[str, Any] | None = None
        self._mongodb_client: MongoClient | None = None
        self._mongodb_database: MongoDatabase | None = None

        if connect_mariadb:
            self.connect_mariadb()
        if connect_mongodb:
            self.connect_mongodb()

    # -------------------------------------------------------------------------
    # Story : database_role을 공식 Role 이름으로 정규화한다.
    # -------------------------------------------------------------------------
    @classmethod
    def _normalize_database_role(cls, database_role: str) -> str:
        normalized_role = database_role.strip().upper()
        if normalized_role not in cls._ROLE_PREFIX_MAP:
            raise ValueError(f"Unknown database_role: {database_role}")
        return normalized_role

    # -------------------------------------------------------------------------
    # Story : MariaDB 환경설정을 조회하고 필수값을 검증한다.
    # -------------------------------------------------------------------------
    def _load_mariadb_config(self) -> dict[str, Any]:
        prefix = f"{self._environment_prefix}_MARIADB"
        repository_fallback_yn = self.database_role in {
            "STORY",
            "STORY_PLATFORM",
        }

        def resolve(role_key: str, repository_key: str) -> str | None:
            role_value = os.getenv(f"{prefix}_{role_key}")
            if role_value or not repository_fallback_yn:
                return role_value
            return os.getenv(repository_key)

        def resolve_database() -> str | None:
            role_database = os.getenv(f"{prefix}_DATABASE")
            if role_database or not repository_fallback_yn:
                return role_database
            return DatabaseManager().get_database_name(self.database_role)

        config = {
            "host": resolve("HOST", "SPS_REPOSITORY_HOST") or "127.0.0.1",
            "port": resolve("PORT", "SPS_REPOSITORY_PORT") or "3306",
            "user": resolve("USER", "SPS_REPOSITORY_USER"),
            "password": resolve("PASSWORD", "SPS_REPOSITORY_PASSWORD"),
            "database": resolve_database(),
        }
        self._validate_required_config(config, f"MariaDB/{self.database_role}")
        return config

    # -------------------------------------------------------------------------
    # Story : MongoDB 환경설정을 Role별 설정 우선순위로 조회한다.
    # -------------------------------------------------------------------------
    def _load_mongodb_config(self) -> dict[str, Any]:
        if self._mongodb_config is not None:
            return self._mongodb_config

        prefix = f"{self._environment_prefix}_MONGODB"

        def resolve(config_key: str) -> str | None:
            return os.getenv(f"{prefix}_{config_key}") or os.getenv(
                f"MONGODB_{config_key}"
            )

        mongodb_uri = resolve("URI")
        if not mongodb_uri:
            host = resolve("HOST")
            port = resolve("PORT") or "27017"
            user = resolve("USER")
            password = resolve("PASSWORD")
            if host and user and password:
                mongodb_uri = (
                    f"mongodb://{quote_plus(user)}:{quote_plus(password)}@{host}:{port}/"
                )

        config = {
            "uri": mongodb_uri,
            "database": (
                os.getenv(f"{prefix}_DATABASE")
                or os.getenv("MONGODB_DATABASE")
            ),
            "server_selection_timeout_ms": int(
                os.getenv(
                    f"{prefix}_SERVER_SELECTION_TIMEOUT_MS",
                    os.getenv("MONGODB_SERVER_SELECTION_TIMEOUT_MS", "5000"),
                )
            ),
        }
        self._validate_required_config(
            {"uri": config["uri"], "database": config["database"]},
            f"MongoDB/{self.database_role}",
        )
        self._mongodb_config = config
        return config

    @staticmethod
    def _validate_required_config(config: Mapping[str, Any], config_name: str) -> None:
        missing = [key for key, value in config.items() if value is None or value == ""]
        if missing:
            raise ValueError(f"Missing database config for {config_name}: {missing}")

    # -------------------------------------------------------------------------
    # Story : MariaDB 연결을 생성하거나 기존 연결을 반환한다.
    # -------------------------------------------------------------------------
    def connect_mariadb(self):
        if self.connection is not None and getattr(self.connection, "open", False):
            return self.connection

        self.connection = pymysql.connect(
            host=self.config["host"],
            port=int(self.config["port"]),
            user=self.config["user"],
            password=self.config["password"],
            database=self.config["database"],
            charset="utf8mb4",
            cursorclass=pymysql.cursors.DictCursor,
            autocommit=False,
        )
        return self.connection

    # -------------------------------------------------------------------------
    # Story : MongoDB Client와 Database를 지연 생성한다.
    # -------------------------------------------------------------------------
    def connect_mongodb(self) -> MongoDatabase:
        if self._mongodb_client is not None and self._mongodb_database is not None:
            return self._mongodb_database

        config = self._load_mongodb_config()
        self._mongodb_client = MongoClient(
            config["uri"],
            serverSelectionTimeoutMS=config["server_selection_timeout_ms"],
        )
        self._mongodb_database = self._mongodb_client[config["database"]]
        return self._mongodb_database

    # -------------------------------------------------------------------------
    # MariaDB Transaction
    # -------------------------------------------------------------------------
    def begin(self) -> None:
        self.connect_mariadb().begin()

    def commit(self) -> None:
        self.connect_mariadb().commit()

    def rollback(self) -> None:
        self.connect_mariadb().rollback()

    # -------------------------------------------------------------------------
    # MariaDB Query
    # -------------------------------------------------------------------------
    def fetch_all(self, sql: str, params=None) -> list[dict[str, Any]]:
        with self.connect_mariadb().cursor() as cursor:
            cursor.execute(sql, params)
            return list(cursor.fetchall())

    def fetch_one(self, sql: str, params=None) -> dict[str, Any] | None:
        with self.connect_mariadb().cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchone()

    def execute(self, sql: str, params=None) -> int:
        with self.connect_mariadb().cursor() as cursor:
            return cursor.execute(sql, params)

    def execute_many(self, sql: str, params: Sequence[Any]) -> int:
        with self.connect_mariadb().cursor() as cursor:
            return cursor.executemany(sql, params)

    def last_insert_id(self) -> int:
        row = self.fetch_one("SELECT LAST_INSERT_ID() AS last_insert_id")
        if not row:
            raise RuntimeError("LAST_INSERT_ID() did not return a row.")
        return int(row["last_insert_id"])

    # -------------------------------------------------------------------------
    # MongoDB Access
    # -------------------------------------------------------------------------
    def get_mongodb_database(self) -> MongoDatabase:
        return self.connect_mongodb()

    def get_collection(self, collection_name: str) -> Collection:
        normalized_name = self._validate_collection_name(collection_name)
        return self.connect_mongodb()[normalized_name]

    @staticmethod
    def _validate_collection_name(collection_name: str) -> str:
        normalized_name = collection_name.strip()
        if not normalized_name:
            raise ValueError("collection_name is required.")
        if "\x00" in normalized_name or normalized_name.startswith("system."):
            raise ValueError("collection_name is not allowed.")
        return normalized_name

    # -------------------------------------------------------------------------
    # MongoDB CRUD
    # -------------------------------------------------------------------------
    def list_collection_names(self) -> list[str]:
        return sorted(self.connect_mongodb().list_collection_names())

    def insert_one(
        self,
        collection_name: str,
        document: Mapping[str, Any],
    ) -> InsertOneResult:
        return self.get_collection(collection_name).insert_one(dict(document))

    def insert_many(
        self,
        collection_name: str,
        documents: Iterable[Mapping[str, Any]],
        *,
        ordered: bool = True,
    ) -> InsertManyResult:
        normalized_documents = [dict(document) for document in documents]
        if not normalized_documents:
            raise ValueError("documents must contain at least one document.")
        return self.get_collection(collection_name).insert_many(
            normalized_documents,
            ordered=ordered,
        )

    def find_one(
        self,
        collection_name: str,
        filter_document: Mapping[str, Any] | None = None,
        projection: Mapping[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        return self.get_collection(collection_name).find_one(
            dict(filter_document or {}),
            projection,
        )

    def find(
        self,
        collection_name: str,
        filter_document: Mapping[str, Any] | None = None,
        projection: Mapping[str, Any] | None = None,
        *,
        limit: int | None = None,
        sort: Sequence[tuple[str, int]] | None = None,
    ) -> list[dict[str, Any]]:
        cursor = self.get_collection(collection_name).find(
            dict(filter_document or {}),
            projection,
        )
        if sort:
            cursor = cursor.sort(list(sort))
        if limit is not None:
            if limit <= 0:
                raise ValueError("limit must be positive.")
            cursor = cursor.limit(limit)
        return list(cursor)

    def update_one(
        self,
        collection_name: str,
        filter_document: Mapping[str, Any],
        update_document: Mapping[str, Any],
        *,
        upsert: bool = False,
    ) -> UpdateResult:
        return self.get_collection(collection_name).update_one(
            dict(filter_document),
            dict(update_document),
            upsert=upsert,
        )

    def delete_one(
        self,
        collection_name: str,
        filter_document: Mapping[str, Any],
    ) -> DeleteResult:
        return self.get_collection(collection_name).delete_one(dict(filter_document))

    def aggregate(
        self,
        collection_name: str,
        pipeline: Iterable[Mapping[str, Any]],
    ) -> list[dict[str, Any]]:
        normalized_pipeline = [dict(stage) for stage in pipeline]
        return list(self.get_collection(collection_name).aggregate(normalized_pipeline))

    def count_documents(
        self,
        collection_name: str,
        filter_document: Mapping[str, Any] | None = None,
    ) -> int:
        return self.get_collection(collection_name).count_documents(
            dict(filter_document or {})
        )

    def rename_collection(
        self,
        source_name: str,
        target_name: str,
    ) -> str:
        """컬렉션 이름만 바꾸고 바뀐 이름을 돌려준다(2026-10-24 추가).

        목적: harness mongodb_rename_collection 도구가 이 메서드를 호출하지만 실제 클래스에
              없어서(테스트 가짜 객체에만 존재) 적용 단계에서 AttributeError가 나던 버그 수정.
        주의: dropTarget=False로 이미 있는 대상 컬렉션을 절대 덮어쓰지 않는다(데이터 삭제 방지).
              이름은 영문/숫자/밑줄만 허용하고, 원본과 대상이 같으면 거부한다.
        """
        import re as _re  # 모듈 import 구역을 건드리지 않기 위해 지역 import

        pattern = _re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
        if not isinstance(source_name, str) or not pattern.fullmatch(source_name):
            raise ValueError("source_name must be a plain collection name.")
        if not isinstance(target_name, str) or not pattern.fullmatch(target_name):
            raise ValueError("target_name must be a plain collection name.")
        if source_name == target_name:
            raise ValueError("source_name and target_name must differ.")
        self.get_collection(source_name).rename(target_name, dropTarget=False)
        return target_name

    # -------------------------------------------------------------------------
    # Health Check
    # -------------------------------------------------------------------------
    def ping_mariadb(self) -> bool:
        self.connect_mariadb().ping(reconnect=True)
        return True

    def ping_mongodb(self) -> bool:
        self.connect_mongodb().command("ping")
        return True

    # -------------------------------------------------------------------------
    # Story : 모든 Database 연결을 종료한다.
    # -------------------------------------------------------------------------
    def close_mariadb(self) -> None:
        if self.connection is not None:
            self.connection.close()
            self.connection = None

    def close_mongodb(self) -> None:
        if self._mongodb_client is not None:
            self._mongodb_client.close()
            self._mongodb_client = None
            self._mongodb_database = None

    def close(self) -> None:
        self.close_mariadb()
        self.close_mongodb()

    def __enter__(self) -> "CommonDatabase":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if exc_type is not None and self.connection is not None:
            self.rollback()
        self.close()


class MariaMongoWriteService:
    """Coordinate MariaDB with compensating MongoDB deletes."""

    def __init__(self, mariadb_database: CommonDatabase, mongodb_database: CommonDatabase) -> None:
        self.mariadb_database = mariadb_database
        self.mongodb_database = mongodb_database
        self._active = False
        self._inserted_mongodb_documents: list[tuple[str, dict[str, Any]]] = []
        # 수정 보상용 기록. (컬렉션명, 대상 필터, 되돌릴 원본 값, 지워야 할 키 목록)
        # 삽입은 삭제로 보상하지만 수정은 원본 값을 되돌려야 하므로 기록 형태가 다르다.
        self._updated_mongodb_documents: list[
            tuple[str, dict[str, Any], dict[str, Any], list[str]]
        ] = []

    def __enter__(self) -> "MariaMongoWriteService":
        self.mariadb_database.begin()
        self._active = True
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        try:
            if exc_type is not None:
                self.mariadb_database.rollback()
                self._compensate_mongodb()
                return
            try:
                self.mariadb_database.commit()
            except Exception:
                self.mariadb_database.rollback()
                self._compensate_mongodb()
                raise
        finally:
            self._active = False

    def _require_active(self) -> None:
        if not self._active:
            raise RuntimeError("active MariaMongoWriteService context is required")

    def execute_verified_mariadb(
        self, sql_text: str, parameters: tuple[Any, ...] = (),
        *, expected_affected_rows: int | None = None,
    ) -> int:
        self._require_active()
        affected_rows = self.mariadb_database.execute(sql_text, parameters)
        if expected_affected_rows is not None and affected_rows != expected_affected_rows:
            raise RuntimeError(
                f"MariaDB affected row count mismatch: expected={expected_affected_rows}, actual={affected_rows}"
            )
        return affected_rows

    def insert_mongodb_document(
        self,
        *,
        collection_name: str,
        document: Mapping[str, Any],
        compensation_filter: Mapping[str, Any] | None = None,
    ) -> Any:
        self._require_active()
        result = self.mongodb_database.insert_one(collection_name, document)
        inserted_id = result.inserted_id
        delete_filter = (
            dict(compensation_filter)
            if compensation_filter is not None
            else {"_id": inserted_id}
        )
        self._inserted_mongodb_documents.append((collection_name, delete_filter))
        return inserted_id

    def update_mongodb_document(
        self,
        *,
        collection_name: str,
        filter_document: Mapping[str, Any],
        set_fields: Mapping[str, Any],
        expected_matched_count: int | None = 1,
    ) -> int:
        """이미 저장된 MongoDB 문서의 일부 필드를 수정하고 실패 시 원본으로 되돌린다.

        용도
            채점·선정처럼 먼저 저장된 문서에, 일정 기간이 지난 뒤 사후 관측 결과를
            덧붙여야 하는 경우에 쓴다. 예: stock_korea_daily_score 의 verdict_json.
            insert_mongodb_document 는 새 문서만 만들 수 있어 이 경로가 필요하다.

        보상 설계
            수정 직전 원본을 find_one 으로 읽어 두고, 바꾸려는 키 중 원본에 없던 키는
            따로 모아 둔다. MariaDB 가 실패해 롤백되면 _compensate_mongodb 가
            원본 값을 다시 써 넣고 새로 생긴 키는 지워 수정 이전 상태로 되돌린다.
            문서 전체를 교체하지 않고 건드린 키만 되돌리므로, 같은 문서의 다른 필드는
            보존된다.

        인자
            collection_name       : 대상 컬렉션
            filter_document       : 수정 대상을 고르는 필터. 1건을 특정해야 한다.
            set_fields            : $set 으로 넣을 필드. 비어 있으면 거부한다.
            expected_matched_count: 기대 일치 건수. 기본 1. None 이면 검사하지 않는다.

        반환
            실제 일치한 문서 수(matched_count).

        예외
            RuntimeError : 활성 컨텍스트가 아니거나 기대 건수와 다를 때
            ValueError   : set_fields 가 비었을 때
        """
        self._require_active()
        if not set_fields:
            raise ValueError("set_fields must not be empty.")

        # 1) 수정 전 원본을 확보한다. 없으면 되돌릴 근거가 없으므로 진행하지 않는다.
        original = self.mongodb_database.find_one(collection_name, filter_document)
        if original is None:
            if expected_matched_count in (None, 0):
                return 0
            raise RuntimeError(
                f"MongoDB document not found for update: collection={collection_name}"
            )

        # 2) 되돌릴 값과 지울 키를 가른다. 원본에 없던 키는 복원 시 삭제해야 한다.
        restore_values = {key: original[key] for key in set_fields if key in original}
        added_keys = [key for key in set_fields if key not in original]
        restore_filter = {"_id": original["_id"]}

        # 3) 보상 기록을 먼저 남긴 뒤 수정한다(수정 후 예외가 나도 되돌릴 수 있도록).
        self._updated_mongodb_documents.append(
            (collection_name, restore_filter, restore_values, added_keys)
        )
        result = self.mongodb_database.update_one(
            collection_name, filter_document, {"$set": dict(set_fields)}
        )
        matched_rows = int(result.matched_count)
        if expected_matched_count is not None and matched_rows != expected_matched_count:
            raise RuntimeError(
                f"MongoDB matched document count mismatch: "
                f"expected={expected_matched_count}, actual={matched_rows}"
            )
        return matched_rows

    def _compensate_mongodb(self) -> None:
        # 수정분을 먼저 되돌린다. 삽입 후 수정한 문서라면 뒤이어 삭제되므로 순서가 안전하다.
        for collection_name, restore_filter, restore_values, added_keys in reversed(
            self._updated_mongodb_documents
        ):
            restore_document: dict[str, Any] = {}
            if restore_values:
                restore_document["$set"] = dict(restore_values)
            if added_keys:
                restore_document["$unset"] = {key: "" for key in added_keys}
            if restore_document:
                self.mongodb_database.update_one(
                    collection_name, restore_filter, restore_document
                )
        self._updated_mongodb_documents.clear()
        for collection_name, delete_filter in reversed(self._inserted_mongodb_documents):
            self.mongodb_database.delete_one(collection_name, delete_filter)
        self._inserted_mongodb_documents.clear()

def reserve_document_master_id(
    repository: Any, mcm_class: Mapping[str, Any], actor: str,
    client_ip: str, program_id: str,
) -> str:
    """Commit a unique Level 4 MCM document ID before the business write.

    The active Rule and Blueprint decide the date/time and sequence. The
    Level 3 MCM class Object ID is never reused as a document instance ID.
    A consumed sequence is not reused when a later Mongo/Maria write fails.
    """
    # Import locally: the Identifier Engine itself uses CommonDatabase.
    from engine.identifier.coordinator import IdentifierCoordinator

    if mcm_class.get("object_code") != "MCM" or int(mcm_class.get("object_level", -1)) != 3:
        raise ValueError("An active Level 3 MCM class Object is required.")
    class_id = normalize_required_text(mcm_class.get("object_id"), "MCM.object_id")
    if mcm_class.get("target_identifier_field") != "mongodb_document_master_id":
        raise ValueError("MCM target_identifier_field must be mongodb_document_master_id.")

    # The Rule still receives MCM class metadata; only its physical target is the Link column.
    metadata = dict(mcm_class)
    metadata["object_name"] = f"{repository.database_name}.sp_object_execution_link"
    coordinator = IdentifierCoordinator(repository)
    maximum_length = coordinator.resolve_identifier_maximum_length(object_metadata=metadata)
    request, prepared = coordinator.prepare_registered_object(
        object_metadata=metadata, created_by=actor, updated_by=actor,
        client_ip=client_ip, program_id=program_id,
    )
    if prepared["object_level"] != 4:
        raise ValueError("mongodb_document_master_id must resolve to Level 4 from the active Rule.")

    coordinator.acquire(prepared)
    try:
        repository.begin()
        try:
            resolution = coordinator.resolve(
                request=request, prepared=prepared, maximum_length=maximum_length,
            )
            identifier = resolution.identifier
            if resolution.object_level != 4 or identifier == class_id:
                raise ValueError("Level 4 document ID must differ from the Level 3 MCM class ID.")
            repository.commit()
            return identifier
        except Exception:
            repository.rollback()
            raise
    finally:
        coordinator.release(prepared)
