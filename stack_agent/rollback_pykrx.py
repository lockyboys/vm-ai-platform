"""pykrx 설치로 올라간 의존 패키지 되돌리기 (2026-12-07, 사용자 승인).

왜 필요한가
- pykrx 설치가 numpy 1.26.4→2.4.6, pandas 2.1.4→2.3.3, matplotlib 3.8.2→3.11.2 로 올렸고
  scikit-learn 1.4.0(numpy<2.0 요구)이 호환 불가 상태가 되었다.
- pykrx 는 KRX 로그인(KRX_ID/KRX_PW)이 있어야 지수 구성종목을 주므로 목적도 달성하지 못했다.
  따라서 되돌리고 제거한다.

실행하는 명령 (사용자 승인 완료)
    {venv python} -m pip install numpy==1.26.4 pandas==2.1.4 matplotlib==3.8.2
    {venv python} -m pip uninstall -y pykrx
- sudo 를 쓰지 않는다. /data/vm_project/venv 안에서만 동작한다.
- 버전을 고정 설치하므로 다른 패키지를 임의로 올리지 않는다.

검증
- 설치 메시지를 믿지 않고, 복구 뒤 실제로 import 해서 버전을 확인한다.
  numpy / pandas / matplotlib / sklearn 네 가지를 모두 확인한다.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo('Asia/Seoul')

PINNED = ['numpy==1.26.4', 'pandas==2.1.4', 'matplotlib==3.8.2']


def run(command: list[str]) -> dict:
    """명령 1건을 실행하고 종료코드와 로그 끝부분만 돌려준다."""
    completed = subprocess.run(command, capture_output=True, text=True, timeout=900)
    return dict(command=' '.join(command), returncode=completed.returncode,
                stdout_tail=completed.stdout[-600:], stderr_tail=completed.stderr[-600:])


def main() -> None:
    print(json.dumps(dict(run_at_kst=datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S'),
                          plan=['pin install', 'uninstall pykrx', 'verify import']),
                     ensure_ascii=False))

    # ① 고정 버전으로 되돌린다.
    print(json.dumps(run([sys.executable, '-m', 'pip', 'install', *PINNED]), ensure_ascii=False))
    # ② 목적을 달성하지 못한 pykrx 를 제거한다.
    print(json.dumps(run([sys.executable, '-m', 'pip', 'uninstall', '-y', 'pykrx']),
                     ensure_ascii=False))

    # ③ 실제 import 로 검증한다. 설치 로그만 보고 복구됐다고 판단하지 않는다.
    verified = {}
    for module_name in ('numpy', 'pandas', 'matplotlib', 'sklearn'):
        try:
            module = __import__(module_name)
            verified[module_name] = getattr(module, '__version__', '미확인')
        except Exception as exc:
            verified[module_name] = f'import 실패: {type(exc).__name__}'
    # pykrx 는 제거됐어야 하므로 import 실패가 정상이다.
    try:
        __import__('pykrx')
        verified['pykrx'] = '아직 설치됨(제거 실패)'
    except Exception:
        verified['pykrx'] = '제거됨(정상)'

    print(json.dumps(dict(verified=verified), ensure_ascii=False))


if __name__ == '__main__':
    main()
