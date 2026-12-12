"""config.py 의 GPU IP 한 줄 + 그 수정 스크립트 2개만 골라 커밋한다 (2026-11-17, 일회용, LuckyBoys 커밋 승인).

commit_fatal_config_part_20261116.py 와 같은 방식:
- config.py 작업 트리에는 다른 세션의 미커밋 변경이 있어 파일 통째로 커밋하면 안 된다.
- index 에는 다른 세션이 스테이징한 파일 2개가 있어 일반 `git commit` 도 쓸 수 없다.
→ 임시 index(GIT_INDEX_FILE)에서 'HEAD 의 config.py + IP 한 줄 교체'와 스크립트 2개로 트리를 만들어 커밋하고,
  진짜 index 는 이 세 항목만 새 HEAD 와 같게 맞춘다.
백업 파일(harness/backups/gpu_host_20261116/config.py)은 다른 세션의 미커밋 내용이 들어 있어 커밋하지 않는다.
인자 없으면 dry-run, sys.argv[1] == "--apply" 일 때만 커밋. push 하지 않는다.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPLY = len(sys.argv) > 1 and sys.argv[1] == "--apply"
OLD = '        "host": os.getenv("SPS_GPU_SSH_HOST", "34.64.134.46"),'
NEW = '        "host": os.getenv("SPS_GPU_SSH_HOST", "8.230.3.46"),   # 2026-11-16 AI 서버 재기동으로 IP 변경(이전 34.64.134.46)'
SCRIPTS = ["FastAPI/LangGraph/fix_gpu_host_20261116.py", "FastAPI/LangGraph/run_fix_gpu_host_20261116.py"]
MESSAGE = ("chore(config): update GPU server default IP to 8.230.3.46\n\n"
           "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
           "Claude-Session: https://claude.ai/code/session_01PXp2JKBTsb3CZKbbPSQjrV\n")


def git(*args: str, data: bytes | None = None, env: dict | None = None) -> str:
    """git 실행. 실패하면 예외로 멈춘다."""
    done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, input=data, check=False,
                          env={**os.environ, **(env or {})})
    if done.returncode != 0:
        raise RuntimeError(f"git {args[0]} 실패: {done.stderr.decode(errors='replace')[:400]}")
    return done.stdout.decode("utf-8")


def main() -> int:
    head = git("show", "HEAD:config.py")
    current = (ROOT / "config.py").read_text(encoding="utf-8")
    # 검사: HEAD 에는 옛 줄이 1번, 작업 트리에는 새 줄이 1번 있어야 한다
    if head.count(OLD) != 1 or current.count(NEW) != 1:
        print(f"[중단] HEAD 옛 줄 {head.count(OLD)}번 / 작업 트리 새 줄 {current.count(NEW)}번 (각 1번이어야 함)")
        return 1
    staged = head.replace(OLD, NEW, 1)
    compile(staged, "config.py", "exec")
    for path in SCRIPTS:
        compile((ROOT / path).read_text(encoding="utf-8"), path, "exec")
    print("[검사] config.py 는 IP 한 줄만 바뀜, 스크립트 2개 문법 통과")
    if not APPLY:
        print("[dry-run] 커밋하지 않았습니다.")
        return 0
    old_head = git("rev-parse", "HEAD").strip()
    blobs = {"config.py": git("hash-object", "-w", "--stdin", data=staged.encode("utf-8")).strip()}
    for path in SCRIPTS:
        blobs[path] = git("hash-object", "-w", "--", path).strip()
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git("read-tree", "HEAD", env=env)
        for path, blob in blobs.items():
            git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
        tree = git("write-tree", env=env).strip()
    new = git("commit-tree", tree, "-p", old_head, data=MESSAGE.encode("utf-8")).strip()
    git("update-ref", "-m", "commit: gpu host ip", "HEAD", new, old_head)
    for path, blob in blobs.items():          # 진짜 index 는 이 세 항목만 새 HEAD 와 맞춤
        git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    print(git("show", "--stat", "--format=%h %s", "HEAD"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
