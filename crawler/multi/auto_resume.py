import os, subprocess, time, select
from pathlib import Path

CRAWLER_DIR = Path("/data/vm_project/crawler")
ENV = {**os.environ, "TMPDIR": "/data/vm_project/crawler/tmp"}
CMD = ["npx", "tsx", "multi/multi_insurer_terms_crawler.ts", "--target=meritz", "--limit=0", "--download"]

while True:
    proc = subprocess.Popen(CMD, cwd=CRAWLER_DIR, env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    last_out = time.time()
    while proc.poll() is None:
        r, _, _ = select.select([proc.stdout], [], [], 1.0)
        if r:
            line = proc.stdout.readline()
            if line:
                print(line, end="", flush=True)
                last_out = time.time()
        elif time.time() - last_out > 45:
            print("\n[워치독] 45초 무응답 감지 -> 재시작해 이어받습니다...", flush=True)
            proc.kill()
            proc.wait()
            break
    if proc.returncode == 0:
        print("\n[완료] 메리츠 전체 수집이 정상 종료되었습니다!")
        break
    time.sleep(2)
