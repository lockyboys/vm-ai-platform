"""
File Story: MongoDB 컬렉션 Object 를 sp_object/sp_erd/sp_entity/sp_attribute/sp_object_lifecycle 에
            등록할 때 어떤 값들을 넣어야 하는지, 이미 등록된 agent_long_term_memory 선례를 그대로 조회한다.

왜 필요한가:
    - stock_korea_daily_score 컬렉션 Object 는 미등록으로 확인됐다(sp_object_probe.py 결과).
    - 새로 등록할 때 값을 지어내면 Repository First 원칙에 어긋난다.
      이미 등록된 동종 Object(agent_long_term_memory, object_id SP_RP_MCO_20260928_00003)의
      실제 행을 그대로 읽어 형식을 확인한다.
    - sp_entity 는 mongodb_collection_id 가 NULL 이면 Table 계약, 값이 있으면 Mongo Collection 계약이다
      (sp_entity 테이블 COMMENT 의 ENGINE_GUIDE).

출력: 표준출력 JSON. 읽기 전용이며 어떤 행도 만들지 않는다.

Change History:
    - 20261207 | CLAUDE | 최초 작성. 읽기 전용 조회만 수행.
"""

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from common.database import CommonDatabase  # noqa: E402

# 본보기로 삼을 기존 MongoDB 컬렉션 Object. sp_object_probe.py 실행으로 확인한 실제 값이다.
SAMPLE_COLLECTION_OBJECT_ID = "SP_RP_MCO_20260928_00003"


def main() -> None:
    """선례 조회 5건을 수행한다.

    sp_object_row        : 컬렉션 Object 의 전체 컬럼. 새 Object 의 INSERT 컬럼 목록을 여기서 정한다.
    sp_entity_rows       : 같은 Object 의 Entity 행. mongodb_collection_id 가 채워져 있어야 Mongo 계약이다.
    sp_attribute_rows    : Entity 하위 Attribute(= BSON 필드) 정의.
    lifecycle_rows       : sp_object_lifecycle 에 어떤 상태/이벤트 코드가 들어가는지.
    execution_link_rows  : sp_object_execution_link 에 실제로 저장된 최근 3건. 컬럼 사용 예시.
    """
    repository = CommonDatabase(database_role="STORY", connect_mongodb=False)
    try:
        sp_object_row = repository.fetch_all(
            "SELECT * FROM sp_object WHERE object_id = %s",
            (SAMPLE_COLLECTION_OBJECT_ID,),
        )
        sp_entity_rows = repository.fetch_all(
            "SELECT * FROM sp_entity WHERE object_id = %s OR mongodb_collection_id = %s",
            (SAMPLE_COLLECTION_OBJECT_ID, SAMPLE_COLLECTION_OBJECT_ID),
        )
        # Attribute 는 Entity 에 매달린다. Entity 가 나오면 그 entity_id 로 다시 조회한다.
        entity_ids = [row.get("entity_id") for row in sp_entity_rows if row.get("entity_id")]
        if entity_ids:
            placeholders = ", ".join(["%s"] * len(entity_ids))
            sp_attribute_rows = repository.fetch_all(
                f"SELECT * FROM sp_attribute WHERE entity_id IN ({placeholders}) LIMIT 10",
                tuple(entity_ids),
            )
        else:
            sp_attribute_rows = []

        lifecycle_rows = repository.fetch_all(
            "SELECT * FROM sp_object_lifecycle ORDER BY created_dt DESC LIMIT 3",
        )
        execution_link_rows = repository.fetch_all(
            "SELECT * FROM sp_object_execution_link ORDER BY created_dt DESC LIMIT 3",
        )

        print(json.dumps({
            "sp_object_row": sp_object_row,
            "sp_entity_rows": sp_entity_rows,
            "sp_attribute_rows": sp_attribute_rows,
            "lifecycle_rows": lifecycle_rows,
            "execution_link_rows": execution_link_rows,
        }, ensure_ascii=False, indent=2, default=str))
    finally:
        repository.close()


if __name__ == "__main__":
    main()
