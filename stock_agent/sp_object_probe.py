"""
File Story: 한국 20종목 일일 채점 보고서를 SPS 3중 저장(MariaDB + MongoDB + sp_object_execution_link)
            으로 바꾸기 전에, Repository 에 어떤 Object 가 이미 등록돼 있는지 사실만 조회한다.

왜 필요한가:
    - 2026-12-07 당시 stack_agent/korea_daily_report.py(현 stock_agent/, 2026-12-09 폴더명 변경)는 MongoDB 에만 저장했다.
      (그 파일은 2026-12-08 에 korea_daily_report_agent.py 로 이름이 바뀌었고 3중 저장이 됐다.)
    - 3중 저장을 하려면 sp_object 에 (1) 컬렉션 Object, (2) MDB(MongoDB Database),
      (3) MCM(MongoDB Document Master), (4) EXECUTION_HISTORY 가 등록돼 있어야 한다.
      FastAPI/LangGraph/agent_memory.py 의 save() 가 그 네 가지를 쓰는 기준 구현이다.
    - 등록 여부를 모른 채 INSERT 를 하면 FK(fk_sp_object_execution_attempt_object) 로 실패한다.
      그래서 쓰기 전에 조회만 한다. 이 스크립트는 읽기 전용이며 어떤 행도 만들지 않는다.

출력:
    표준출력에 JSON 한 덩어리. 키별 의미는 main() 주석에 적었다.

Change History:
    - 20261207 | CLAUDE | 최초 작성. 읽기 전용 조회만 수행.
"""

import json
import sys
from pathlib import Path

# 프로젝트 루트를 import 경로에 올린다. config.py 와 common/ 이 루트에 있다.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.database import CommonDatabase  # noqa: E402  루트 경로 주입 뒤에 import 해야 한다.

# agent_memory.py 가 쓰는 Object Code 들. 우리 보고서도 같은 뼈대를 따라간다.
# MDB = MongoDB Database, MCM = MongoDB Document Master(Level 3 클래스),
# EXECUTION_HISTORY = 실행이력 ID 발급용 Object.
REFERENCE_OBJECT_CODES = ("MDB", "MCM", "MCO", "EXECUTION_HISTORY",
                          "MONGODB_AGENT_LONG_TERM_MEMORY")

# 우리가 쓰려는 MongoDB 컬렉션 이름. 이미 Object 가 있는지 확인한다.
TARGET_COLLECTION = "stock_korea_daily_score"


def main() -> None:
    """읽기 전용 조회 3건을 수행하고 JSON 으로 출력한다.

    reference_objects : agent_memory.py 가 요구하는 Object 들의 현재 등록 상태.
                        없으면 그 Object 부터 등록해야 한다.
    mongodb_objects   : object_code 가 MONGODB_ 로 시작하는 기존 컬렉션 Object 목록.
                        우리 컬렉션 Object 를 만들 때 그대로 따라 쓸 본보기다.
    target_object     : TARGET_COLLECTION 이름이 들어간 Object 가 이미 있는지.
    """
    # 이 보고서의 Object 메타데이터는 STORY(te_story_platform)에 있다. MongoDB 는 쓰지 않는다.
    repository = CommonDatabase(database_role="STORY", connect_mongodb=False)
    try:
        placeholders = ", ".join(["%s"] * len(REFERENCE_OBJECT_CODES))
        reference_objects = repository.fetch_all(
            f"""SELECT object_id, object_code, object_name, object_level,
                       identifier_target_code, target_identifier_field,
                       sequence_scope_code, sequence_length,
                       business_code, domain_code, active_yn, status_code
                FROM sp_object
                WHERE object_code IN ({placeholders})
                  AND deleted_dt IS NULL""",
            tuple(REFERENCE_OBJECT_CODES),
        )

        # 기존 MongoDB 컬렉션 Object 들. 등록 형식을 그대로 베끼기 위해 전체 컬럼을 본다.
        mongodb_objects = repository.fetch_all(
            """SELECT object_id, object_code, object_name, object_level,
                      identifier_target_code, target_identifier_field,
                      sequence_scope_code, sequence_length,
                      business_code, domain_code, active_yn, status_code
               FROM sp_object
               WHERE object_code LIKE 'MONGODB%%'
                 AND deleted_dt IS NULL
               ORDER BY object_code""",
        )

        # 우리 컬렉션용 Object 가 이미 있으면 다시 만들지 않는다.
        target_object = repository.fetch_all(
            """SELECT object_id, object_code, object_name, object_level
               FROM sp_object
               WHERE (object_code LIKE %s OR object_name LIKE %s)
                 AND deleted_dt IS NULL""",
            (f"%{TARGET_COLLECTION.upper()}%", f"%{TARGET_COLLECTION}%"),
        )

        print(json.dumps({
            "target_collection": TARGET_COLLECTION,
            "reference_objects": reference_objects,
            "mongodb_objects": mongodb_objects,
            "target_object": target_object,
        }, ensure_ascii=False, indent=2, default=str))
    finally:
        # 조회만 했으므로 commit/rollback 은 필요 없다. 연결만 닫는다.
        repository.close()


if __name__ == "__main__":
    main()
