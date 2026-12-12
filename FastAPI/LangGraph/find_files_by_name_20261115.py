"""파일 이름으로 프로젝트 파일 찾기(읽기 전용, 2026-11-15). 이름에 'mariadb'와 'memory'가 모두 들어간 .py 파일을 출력한다.
venv·node_modules·.git·backups 폴더는 건너뛴다."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKIP = {"venv", "node_modules", ".git", "__pycache__"}
for path in ROOT.rglob("*.py"):
    if SKIP & set(path.parts):
        continue
    name = path.name.lower()
    if "mariadb" in name and "memory" in name:
        print(path.relative_to(ROOT), path.stat().st_size)
