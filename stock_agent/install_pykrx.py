"""pykrx 설치 (2026-12-07, 사용자 승인 1회성).

왜 필요한가
- 가치 점수의 비교 모집단을 '후보 20종목'(근거 없음)에서 'KOSPI200'(공개 지수)으로 바꾸기로 했다.
- KOSPI200 구성종목 목록을 받을 수단이 필요하고, pykrx 의 get_index_portfolio_deposit_file()
  이 지수 구성종목을 그대로 돌려준다.

실행하는 명령 (사용자 승인 완료)
    {sys.executable} -m pip install pykrx
- sys.executable 은 MCP 실행기가 쓰는 venv 파이썬이므로 /data/vm_project/venv 에 설치된다.
- sudo 를 쓰지 않는다. 시스템 파이썬을 건드리지 않는다.

안전 원칙
- 설치 후 import 가 되는지와 버전만 확인한다. 다른 패키지를 함께 설치하지 않는다.
- 표준출력/표준에러는 길 수 있어 마지막 부분만 보여 준다.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')


def main() -> None:
    command = [sys.executable, '-m', 'pip', 'install', 'pykrx']
    print(json.dumps(dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          command=' '.join(command)), ensure_ascii=False))
    completed = subprocess.run(command, capture_output=True, text=True, timeout=600)
    # 설치 로그는 길어서 끝부분만 남긴다. 실패 원인은 보통 마지막 줄에 나온다.
    print(json.dumps(dict(returncode=completed.returncode,
                          stdout_tail=completed.stdout[-800:],
                          stderr_tail=completed.stderr[-800:]), ensure_ascii=False))

    # 설치가 실제로 쓸 수 있는 상태인지 import 로 확인한다(설치 성공 메시지만 믿지 않는다).
    try:
        import pykrx
        from pykrx import stock
        version = getattr(pykrx, '__version__', '미확인')
        tickers = stock.get_index_portfolio_deposit_file('1028')  # 1028 = KOSPI200
        print(json.dumps(dict(import_ok=True, version=version,
                              kospi200_count=len(tickers),
                              sample=list(tickers)[:5]), ensure_ascii=False))
    except Exception as exc:
        print(json.dumps(dict(import_ok=False, error_type=type(exc).__name__,
                              error=str(exc)[:200]), ensure_ascii=False))


if __name__ == '__main__':
    main()
