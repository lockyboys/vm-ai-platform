# crontab/toggle_global_stock_agent.py
# sps-global-stock-agent 크론 한 줄의 주석(#)을 풀거나 다시 달고, 바꾸기 전 crontab 을 백업한다.
"""주석 처리된 6개 시장 보고서 예약을 되살리거나 다시 멈추고, 백업으로 되돌린다.

왜 이 파일이 필요한가
    2026-12-07 22:36 에 LuckyBoys 가 sps-global-stock-agent 예약 줄 앞에 '#' 을 붙여
    멈춰 뒀다. 그 줄을 손으로 고치면 오타 한 글자로 다른 예약까지 날아갈 수 있어,
    표식이 붙은 '한 줄'만 건드리는 스크립트로 만든다.

★ 되살리기 전에 반드시 알아야 할 것 (2026-12-08 확인된 사실)
    이 예약이 실행하는 crontab/global_stock_agent.py 는 analyse() 안에서 Gemini 검색으로
    6개 시장 공통 보고기간을 정한다. 그 검색이 grounding 없이 돌아와(원인 미확인)
    채점이 '분석 보류'로 끝난다. 즉 지금 주석을 풀면 매일 07시에 '분석 보류' 메시지가
    텔레그램으로 간다. 멈춰 둔 이유가 바로 그것이다.
    되살리는 것이 의미 있으려면 analyse() 의 국내 구간을 DART 경로로 바꾸거나
    grounding 문제를 먼저 해결해야 한다. 이 스크립트는 그 판단을 대신하지 않는다.

실행 (Harness 의 input_text 로 모드를 넘긴다. argv 허용 목록을 건드리지 않기 위함)
    preview  : 지금 상태만 보여 준다. crontab 을 바꾸지 않는다.
    enable   : 표식 줄의 맨 앞 '#' 을 떼어 예약을 되살린다.
    disable  : 표식 줄 맨 앞에 '#' 을 붙여 예약을 멈춘다.
    restore  : 둘째 줄로 백업 파일 경로를 함께 넘기면 그 내용으로 crontab 전체를 덮어쓴다.
               예) input_text = "restore\n/home/jeaje/crontab_backup_20261208_003851.txt"

안전 원칙
    - 표식(MARK)이 붙은 줄만 건드린다. 다른 줄은 글자 하나도 바꾸지 않는다.
    - 대상 줄이 0개거나 2개 이상이면 아무것도 하지 않고 멈춘다(사람이 판단할 일).
    - 바꾸기 전 crontab 전문을 홈 디렉터리에 시각이 붙은 파일로 백업한다.
    - 설치 직전에 다시 읽어 그 사이 다른 변경이 있었는지 확인하고, 설치 후 재조회로 대조한다.
    - restore 는 전체를 덮어쓰므로, 덮어쓰기 전 현재 내용도 따로 백업한다.

Change History:
    - 20261208 | CLAUDE | 최초 작성.
"""
import os
import pwd
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

# 이 표식이 붙은 줄만 대상으로 삼는다. register_global_stock_agent.py 가 붙인 것과 같은 문자열이다.
MARK = "# sps-global-stock-agent"


def current() -> str:
    """현재 계정의 crontab 내용을 읽는다. '예약 없음'과 조회 실패를 구분한다."""
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True,
                            env={**os.environ, "LC_ALL": "C"})
    if result.returncode == 0:
        return result.stdout
    if result.returncode == 1 and "no crontab for" in result.stderr:
        return ""
    raise RuntimeError("crontab 조회 실패")


def backup(text: str, tag: str) -> Path:
    """바꾸기 전 crontab 전문을 홈 디렉터리에 남긴다(원본 보존)."""
    stamp = datetime.now(KST).strftime("%Y%m%d_%H%M%S")
    path = Path.home() / f"crontab_backup_{tag}_{stamp}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def target_lines(text: str) -> list[tuple[int, str]]:
    """표식이 붙은 줄의 (줄번호, 내용) 목록을 돌려준다. 주석 여부는 가리지 않는다."""
    return [(index, line) for index, line in enumerate(text.splitlines())
            if MARK in line]


def install(updated: str, before: str) -> str:
    """설치 전후를 확인하며 crontab 을 교체한다. 불일치면 실패로 올린다."""
    if current() != before:
        raise RuntimeError("설치 중 다른 예약 변경 감지")
    subprocess.run(["crontab", "-"], input=updated, text=True, check=True)
    after = current()
    if after != updated:
        raise RuntimeError("설치 재조회 불일치")
    return after


def main() -> None:
    """preview 는 상태만, enable/disable 은 한 줄만, restore 는 전체를 덮어쓴다."""
    lines = sys.stdin.read().splitlines() if len(sys.argv) < 2 else sys.argv[1:]
    mode = (lines[0].strip() if lines else "")
    if mode not in {"preview", "enable", "disable", "restore"}:
        raise SystemExit("preview / enable / disable / restore 중 하나가 필요하다")
    # register_global_stock_agent.py 와 같은 계정 조건. 다른 계정 예약을 건드리지 않는다.
    if pwd.getpwuid(os.getuid()).pw_name != "jeaje":
        raise SystemExit("jeaje 계정 필요")

    old = current()

    if mode == "restore":
        if len(lines) < 2 or not lines[1].strip():
            raise SystemExit("restore 는 둘째 줄에 백업 파일 경로가 필요하다")
        source = Path(lines[1].strip())
        if not source.is_file():
            raise SystemExit(f"백업 파일이 없다: {source}")
        restored = source.read_text(encoding="utf-8")
        saved = backup(old, "before_restore")
        after = install(restored, old)
        print("현재 내용 백업:", saved)
        print("복원 원본:", source)
        print("--- crontab -l 재조회 ---")
        print(after, end="")
        return

    found = target_lines(old)
    if len(found) != 1:
        # 0개면 표식 줄이 없고, 2개 이상이면 어느 줄을 고칠지 알 수 없다. 추측하지 않는다.
        raise SystemExit(f"표식 '{MARK}' 줄이 1개가 아니다: {len(found)}개 {found}")
    index, line = found[0]
    commented = line.lstrip().startswith("#")

    if mode == "preview":
        print("대상 줄 번호:", index + 1)
        print("현재 상태:", "주석(멈춤)" if commented else "활성(실행 중)")
        print("현재 내용:", line)
        if commented:
            print("enable 하면:", line.lstrip()[1:].lstrip())
        else:
            print("disable 하면:", "#" + line)
        return

    if mode == "enable":
        if not commented:
            print("이미 활성 상태다. 바꾸지 않는다:", line)
            return
        # 맨 앞 '#' 하나와 그 뒤 공백만 떼어낸다. 줄 안쪽의 MARK 주석은 그대로 둔다.
        new_line = line.lstrip()[1:].lstrip()
    else:  # disable
        if commented:
            print("이미 멈춘 상태다. 바꾸지 않는다:", line)
            return
        new_line = "#" + line

    rows = old.splitlines(keepends=True)
    # 줄바꿈 문자를 보존해서 그 줄만 바꾼다. 다른 줄은 손대지 않는다.
    original = rows[index]
    newline = original[len(original.rstrip("\r\n")):]
    rows[index] = new_line + newline
    updated = "".join(rows)

    saved = backup(old, mode)
    after = install(updated, old)
    print("백업:", saved)
    print("바꾼 줄 번호:", index + 1)
    print("바뀌기 전:", line)
    print("바뀐 뒤  :", new_line)
    print("--- crontab -l 재조회 ---")
    print(after, end="")


if __name__ == "__main__":
    main()
