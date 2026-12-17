"""ETF 구성종목(PDF) 등록·적재 에이전트 테스트 (2026-12-13). 외부 호출(MongoDB·MariaDB) 없음.

- 로더가 저장하는 업무 키가 등록 Attribute 와 1:1 인지(문서 키 ⊆ 등록 정의)
- 실제 데이터 파일(kodex200_pdf_20261211.json)이 200종목·6개 열로 파싱되는지
- 파일 선택·분기·상수 일치·그래프 구성
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from stock_agent import register_etf_pdf_object_agent as reg  # noqa: E402
from stock_agent import load_etf_pdf_agent as loader  # noqa: E402


def test_business_keys_are_registered_attributes():
    """로더가 넣는 업무 키 9개가 모두 등록 ATTRIBUTES 에 있어야 한다(문서 키 ⊆ 등록 정의)."""
    attr_names = {a[0] for a in reg.ATTRIBUTES}
    assert set(loader.BUSINESS_KEYS) <= attr_names
    # save_triple 이 더하는 감사·링크 필드도 등록돼 있어야 한다.
    assert {"mongodb_database_id", "mongodb_collection_id", "mongodb_document_master_id",
            "created_dt", "created_by", "client_ip", "program_id"} <= attr_names


def test_loader_and_register_constants_match():
    assert loader.COLLECTION == reg.COLLECTION_NAME == "stock_etf_pdf"
    assert loader.OBJECT_CODE == reg.OBJECT_CODE == "MONGODB_STOCK_ETF_PDF"
    assert loader.PROGRAM_ID != reg.PROGRAM_ID            # 적재와 등록 PROGRAM_ID 는 달라야 한다


def test_real_data_file_parses_to_200_and_6_columns():
    path = loader.latest_data_file()
    assert path is not None and path.name.startswith("kodex200_pdf_")
    doc = loader.load_document(path)
    assert set(doc) == set(loader.BUSINESS_KEYS)          # 업무 키만, 모두 존재
    assert doc["constituent_count"] == 200 and len(doc["constituents"]) == 200
    assert len(doc["columns"]) == 6
    assert doc["etf_code"] == "069500" and doc["base_date"] == "2026-12-11"
    # 영문 섞인 새 형식 코드(0126Z0)도 그대로 보존됐는지
    assert any(c["code"] == "0126Z0" for c in doc["constituents"])
    # 6개 열이 종목마다 다 있는지(원본 보존 증빙)
    assert all({"code", "name", "shares", "eval_amt", "mktcap", "weight"} <= set(c) for c in doc["constituents"])


def test_load_document_keeps_only_business_keys(tmp_path):
    import json
    f = tmp_path / "kodex200_pdf_19000101.json"
    f.write_text(json.dumps(dict(etf_code="069500", base_date="1900-01-01", 몰래="X", _id="Y")), encoding="utf-8")
    doc = loader.load_document(f)
    assert doc == {"etf_code": "069500", "base_date": "1900-01-01"}   # 업무 키 아닌 것은 버린다


def test_route_after_read():
    assert loader.route_after_read({"document": {"etf_code": "069500"}, "exists": True}) == "exists"
    assert loader.route_after_read({"document": {}, "exists": False}) == "exists"   # 파일 없음
    assert loader.route_after_read({"document": {"etf_code": "069500"}, "exists": False}) == "save"


def test_configure_sets_base_constants():
    reg.configure()
    assert reg.base.COLLECTION_NAME == "stock_etf_pdf"
    assert reg.base.OBJECT_CODE == "MONGODB_STOCK_ETF_PDF"
    assert reg.base.ATTRIBUTES is reg.ATTRIBUTES


def test_build_apps_compile_with_expected_nodes():
    with sqlite3.connect(":memory:", check_same_thread=False) as c:
        rapp = reg.build_app(c)
        assert {"inspect_repository", "report_preview", "sync_attributes", "fix_entity_identifier",
                "issue_identifiers", "insert_repository_rows", "verify_registration"} <= set(rapp.get_graph().nodes)
    with sqlite3.connect(":memory:", check_same_thread=False) as c:
        lapp = loader.build_app(c)
        assert {"read_file", "report_exists", "save_triple", "verify"} <= set(lapp.get_graph().nodes)
