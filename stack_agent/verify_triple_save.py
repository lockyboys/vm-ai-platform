"""
File Story: korea_daily_report_agent.py 의 3중 저장 결과를 MariaDB·MongoDB 양쪽에서 읽어 대조한다.

왜 필요한가:
    사용자 지침의 '증빙' 항목은 세 저장과 commit 을 실제로 확인했을 때만 완료로 인정한다.
    그래서 저장했다는 말 대신 실제 행과 문서를 읽어 세 값이 같은지 보여 준다.

대조 기준:
    sp_execution_history.execution_history_id
      = sp_object_execution_link.object_attempt_id
      = MongoDB 문서의 _id
    그리고 link 의 mongodb_database_id / mongodb_collection_id / mongodb_document_master_id
    세 값이 MongoDB 문서의 같은 이름 키와 일치해야 한다.

출력: 표준출력 JSON. 읽기 전용이며 어떤 행도 만들지 않는다.

Change History:
    - 20261207 | CLAUDE | 최초 작성. 읽기 전용 대조만 수행.
    - 20261208 | CLAUDE | korea_daily_report_agent.py 로 파일 이름이 바뀌어 import 를 고침.
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.database import CommonDatabase  # noqa: E402
from stack_agent.korea_daily_report_agent import (COLLECTION, OBJECT_CODE,  # noqa: E402
                                                  REPOSITORY_ROLE)


def main() -> None:
    """가장 최근 실행 시도 1건을 MariaDB·MongoDB 양쪽에서 읽어 대조한다."""
    repository = CommonDatabase(database_role=REPOSITORY_ROLE, connect_mongodb=False)
    mongodb = CommonDatabase(connect_mariadb=False, connect_mongodb=True)
    try:
        # 이 보고서가 남긴 가장 최근 실행 이력 1건.
        history = repository.fetch_one(
            """SELECT execution_history_id, object_code, object_id, generated_identifier,
                      repository_status_code, mongodb_status_code,
                      execution_status_code, history_status_code,
                      created_by, created_dt, updated_by, updated_dt, program_id
               FROM sp_execution_history
               WHERE object_code = %s
               ORDER BY created_dt DESC, execution_history_id DESC
               LIMIT 1""",
            (OBJECT_CODE,),
        )
        if not history:
            print(json.dumps({"verified": False,
                              "reason": f"sp_execution_history 에 {OBJECT_CODE} 행이 없다"},
                             ensure_ascii=False))
            raise SystemExit(1)

        attempt_id = history["execution_history_id"]

        # 같은 시도 ID 의 실행 링크.
        link = repository.fetch_one(
            """SELECT object_attempt_id, object_id, target_object_id,
                      execution_link_type_code, mongodb_database_id,
                      mongodb_collection_id, mongodb_document_master_id,
                      created_by, created_dt, program_id
               FROM sp_object_execution_link
               WHERE object_attempt_id = %s""",
            (attempt_id,),
        )

        # 같은 시도 ID 의 MongoDB 문서. 큰 필드(results, report)는 요약만 본다.
        document = mongodb.get_collection(COLLECTION).find_one({"_id": attempt_id})
        document_summary = None
        if document:
            document_summary = {
                "_id": document.get("_id"),
                "run_date": document.get("run_date"),
                "run_at_kst": document.get("run_at_kst"),
                "scored": document.get("scored"),
                "score70_only": document.get("score70_only"),
                "hard_exclusion_applied": document.get("hard_exclusion_applied"),
                "selection_status": document.get("selection_status"),
                "mongodb_database_id": document.get("mongodb_database_id"),
                "mongodb_collection_id": document.get("mongodb_collection_id"),
                "mongodb_document_master_id": document.get("mongodb_document_master_id"),
                "created_dt": document.get("created_dt"),
                "created_by": document.get("created_by"),
                "client_ip": document.get("client_ip"),
                "program_id": document.get("program_id"),
                # 감사 필드 중 수정·삭제 계열은 실제 발생 시에만 있어야 한다.
                "has_updated_dt": "updated_dt" in document,
                "has_updated_by": "updated_by" in document,
                "has_deleted_dt": "deleted_dt" in document,
                "has_deleted_by": "deleted_by" in document,
                "results_count": len(document.get("results") or []),
                "report_chars": len(document.get("report") or ""),
                "sent_message_ids": document.get("sent_message_ids"),
            }

        # 세 저장이 같은 시도를 가리키는지, 링크 3키가 문서와 같은지 확인한다.
        checks = {
            "history_exists": history is not None,
            "link_exists": link is not None,
            "document_exists": document is not None,
        }
        if link and document:
            checks["attempt_id_matches_document_id"] = (
                link["object_attempt_id"] == document.get("_id"))
            checks["mongodb_database_id_matches"] = (
                link["mongodb_database_id"] == document.get("mongodb_database_id"))
            checks["mongodb_collection_id_matches"] = (
                link["mongodb_collection_id"] == document.get("mongodb_collection_id"))
            checks["mongodb_document_master_id_matches"] = (
                link["mongodb_document_master_id"]
                == document.get("mongodb_document_master_id"))
            checks["history_status_saved"] = (
                history["history_status_code"] == "SAVED"
                and history["execution_status_code"] == "SUCCESS")

        # 고아 점검: 링크는 있는데 문서가 없거나, 문서는 있는데 링크가 없는 경우.
        orphan_links = repository.fetch_one(
            """SELECT COUNT(*) AS cnt FROM sp_object_execution_link
               WHERE object_id = %s""",
            (history["object_id"],),
        )
        document_total = mongodb.get_collection(COLLECTION).count_documents({})

        print(json.dumps({
            "verified": all(checks.values()),
            "checks": checks,
            "sp_execution_history": history,
            "sp_object_execution_link": link,
            "mongodb_document": document_summary,
            "link_rows_for_object": orphan_links,
            "mongodb_document_total": document_total,
        }, ensure_ascii=False, indent=2, default=str))
    finally:
        mongodb.close()
        repository.close()


if __name__ == "__main__":
    main()
