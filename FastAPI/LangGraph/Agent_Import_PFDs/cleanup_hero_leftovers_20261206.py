# =============================================================================
# File Name   : FastAPI/LangGraph/Agent_Import_PFDs/cleanup_hero_leftovers_20261206.py
# Purpose     : crawler_probe 작업 중 남은 미추적 파일 4개 삭제 (LuckyBoys 지시 2026-12-06 "쓸데없는 것은 지워")
# =============================================================================
# CHANGE HISTORY
# 20261206 | Claude | 최초 작성
# =============================================================================
# 안전 규칙
# - 아래 목록의 파일만 지운다 (와일드카드·폴더 삭제 없음).
# - 각 파일의 sha256 이 Claude 가 만들 때 기록한 값과 정확히 같을 때만 지운다.
#   (그 사이 누가 고쳤으면 지우지 않고 'hash_mismatch' 로 보고)
# - 삭제 전후 존재 여부를 출력해 증빙으로 남긴다.
import hashlib
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]

# 경로 → 만들 때의 sha256 (source_write 결과 / 로컬 동일 파일 해시)
TARGETS = {
    "crawler/tsconfig.json": "fe936290e46cecff09d8a97be3f7f7dec312245c537f748f285d6ec3fe66b2e4",  # 루트에 실수로 만든 파일
    "crawler/insurer_terms/check_env.py": "ca6b138a76545b0506a4a2cf2c1502cfaf8881d36a8a0fc809b37ac45134ca00",  # 실행 불가 위치라 미사용
    "crawler/insurer_terms/src/types.ts": "35f9f1b16643e0f95cb7c177b90b1457064423e98f2d796e209ce548ddaba00b",  # probe.ts 가 쓰지 않음
    "crawler/insurer_terms/src/config.ts": "383ad52fb1e06271ad01b23d669d637fafa74be2635945e2afafec679c55acca",  # probe.ts 가 쓰지 않음
}

results = []
for rel, expected in TARGETS.items():
    path = PROJECT_ROOT / rel
    if not path.is_file():
        results.append({"path": rel, "result": "not_found"})
        continue
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != expected:
        results.append({"path": rel, "result": "hash_mismatch", "actual": actual})
        continue
    path.unlink()
    results.append({"path": rel, "result": "deleted", "exists_after": path.exists()})

print(json.dumps(results, ensure_ascii=False, indent=2))
