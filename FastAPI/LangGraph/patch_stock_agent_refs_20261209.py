# -*- coding: utf-8 -*-
"""
patch_stock_agent_refs_20261209.py
=================================
목적(2026-12-09, LuckyBoys 요청: stack_agent → stock_agent 폴더명 변경 후속)
- source_patch(git apply)가 아래 두 파일의 일부 줄에서 'patch does not apply' 로 실패했다
  (repr 로 확인한 실제 줄 내용은 패치와 같았으나 원인 미확인). 그래서 이 두 파일만
  '정확한 문자열 치환'으로 고친다.
- 각 치환 대상 문자열은 파일에 정확히 1번 있어야 하며, 아니면 아무것도 쓰지 않고 중단한다.
- 바꾸는 것은 경로 문자열(stack_agent → stock_agent)과 변경 이력 주석뿐이다. 로직은 그대로다.

모드(input_text 첫 줄)
  preview : 치환 가능 여부와 바뀔 줄만 출력한다. 파일을 쓰지 않는다(dry-run).
  apply   : 모든 치환이 가능할 때만 파일을 쓰고, 다시 읽어 'stack_agent' 잔존 여부를 보고한다.
"""
import difflib
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# 파일별 (기존 문자열, 새 문자열) 목록. 기존 문자열은 파일에서 정확히 1회 등장해야 한다.
EDITS = {
    "stock_agent/global_stock_agent.py": [
        ("# stack_agent/global_stock_agent.py\n", "# stock_agent/global_stock_agent.py\n"),
        ("- `python stack_agent/global_stock_agent.py --preview`",
         "- `python stock_agent/global_stock_agent.py --preview`"),
        ("- `python stack_agent/global_stock_agent.py`           :",
         "- `python stock_agent/global_stock_agent.py`           :"),
        # 2026-12-07 이력 블록 끝에 2026-12-09 폴더명 변경 이력을 덧붙인다(기존 이력 문장은 보존).
        ("  ⚠ 인자 없이 실행하면 preview=False 가 되어 텔레그램 발송까지 진행되므로 주의할 것.\n",
         "  ⚠ 인자 없이 실행하면 preview=False 가 되어 텔레그램 발송까지 진행되므로 주의할 것.\n"
         "- 2026-12-09 LuckyBoys 요청: 폴더명 오타 stack_agent → stock_agent 로 변경했다\n"
         "  (git mv, import·경로·주석 동시 수정, EXECUTION_ROOTS 도 stock_agent 로 교체).\n"),
    ],
    "stock_agent/korea_daily_report_agent.py": [
        ("  python stack_agent/korea_daily_report_agent.py             # 채점 + 저장 + 발송",
         "  python stock_agent/korea_daily_report_agent.py             # 채점 + 저장 + 발송"),
        ("  python stack_agent/korea_daily_report_agent.py --preview",
         "  python stock_agent/korea_daily_report_agent.py --preview"),
        # 이름 변경 이력에 2026-12-09 항목을 추가한다(기존 2026-12-08 항목은 보존).
        ("  대조가 끊기기 때문이다.\n",
         "  대조가 끊기기 때문이다.\n"
         "- 2026-12-09: 폴더명 오타 stack_agent/ → stock_agent/ (사용자 요청). import·경로·주석만 바꿨고\n"
         "  PROGRAM_ID·OBJECT_CODE 등 Repository 저장값은 그대로 둔다.\n"),
        ("from stack_agent import score_korea20_agent  # noqa: E402",
         "from stock_agent import score_korea20_agent  # noqa: E402"),
        ("#   stack_agent/global_stock_agent.py 의 그래프 규약(노드명·분기·SqliteSaver)",
         "#   stock_agent/global_stock_agent.py 의 그래프 규약(노드명·분기·SqliteSaver)"),
    ],
}


def main() -> None:
    mode = sys.stdin.readline().strip()
    if mode not in {"preview", "apply"}:
        raise SystemExit("input_text 로 preview 또는 apply 필요")

    results = {}
    # 1단계: 모든 파일에서 모든 치환이 가능한지 먼저 확인한다(하나라도 안 되면 전부 중단).
    for rel, edits in EDITS.items():
        path = PROJECT_ROOT / rel
        text = path.read_text(encoding="utf-8")
        new = text
        for old, rep in edits:
            count = new.count(old)
            if count != 1:
                raise SystemExit(f"중단: {rel} 에서 대상 문자열 {count}회 발견(1회여야 함): {old[:60]!r}")
            new = new.replace(old, rep)
        results[rel] = (text, new)

    # 2단계: 바뀔 줄을 unified diff 로 보여 준다.
    for rel, (text, new) in results.items():
        diff = difflib.unified_diff(text.splitlines(), new.splitlines(),
                                    f"a/{rel}", f"b/{rel}", lineterm="", n=0)
        print("\n".join(diff))

    if mode == "preview":
        print("[preview] 파일을 쓰지 않음")
        return

    # 3단계: 쓰기 후 재조회 검증. 'stack_agent' 가 남아 있으면 이력 주석인지 사람이 보도록 출력한다.
    for rel, (_, new) in results.items():
        path = PROJECT_ROOT / rel
        path.write_text(new, encoding="utf-8")
        again = path.read_text(encoding="utf-8")
        if again != new:
            raise RuntimeError(f"재조회 불일치: {rel}")
        left = [i + 1 for i, line in enumerate(again.splitlines()) if "stack_agent" in line]
        print(f"[apply] {rel} 저장 완료, 'stack_agent' 잔존 줄: {left} (이력 주석이면 정상)")


if __name__ == "__main__":
    main()
