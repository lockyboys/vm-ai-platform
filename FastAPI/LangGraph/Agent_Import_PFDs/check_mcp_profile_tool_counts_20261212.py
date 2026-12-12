"""MCP 프로파일 서버에 실제로 등록된 도구 수를 런타임에서 세어 확인하는 점검 스크립트.

배경
----
`harness/tests/test_tool_registry_profiles.py`는 레지스트리 "정의"(PROFILE_TOOL_SPECS)를
검사한다. 이 스크립트는 한 단계 더 나아가, 서버 기동 코드가 실제로 만들어 낸
FastMCP 서버 객체에 몇 개가 "등록"되었는지를 센다. 정의와 등록이 어긋나는 경우
(등록 중 예외가 조용히 삼켜지는 등)를 잡아내는 것이 목적이다.

기대값 (2026-12 분리 설계)
    dev 29 / db 26 / ops 3 / all(=/mcp 하위 호환) 58

사용
    mcp_codex_apps_run_python_source 로 실행하거나
    (venv) python FastAPI/LangGraph/Agent_Import_PFDs/check_mcp_profile_tool_counts_20261212.py

외부 명령(sudo·ssh·curl)을 쓰지 않고, DB에도 접속하지 않는 읽기 전용 점검이다.
"""

from __future__ import annotations

import sys

# 프로파일별 기대 도구 수. 설계가 바뀌면 테스트와 함께 갱신한다.
EXPECTED_COUNTS = {"dev": 29, "db": 26, "ops": 3}


def main() -> int:
    """프로파일 서버별 등록 도구 수를 출력하고, 기대값과 다르면 1을 반환한다."""
    # 서버 모듈을 import 하는 순간 tool_registry._validate_registry_integrity()가
    # 돌면서 프로파일 간 중복·가드 누락·감사 누락을 먼저 검사한다.
    from harness.mcp import sps_harness_server

    failures: list[str] = []

    # 1) 분리 서버(/mcp/dev, /mcp/db, /mcp/ops) 각각의 등록 수를 센다.
    for profile, expected in sorted(EXPECTED_COUNTS.items()):
        server = sps_harness_server.PROFILE_SERVERS[profile]
        actual = len(server._tool_manager.list_tools())
        verdict = "OK" if actual == expected else "MISMATCH"
        print(f"[{verdict}] /mcp/{profile:<3} 기대 {expected:>2}개 / 실제 {actual:>2}개")
        if actual != expected:
            failures.append(f"/mcp/{profile}: 기대 {expected}, 실제 {actual}")

    # 2) 하위 호환 통합 서버(/mcp)는 커스텀 58개 + MCP 기본 프로토콜 도구를 함께 노출할 수
    #    있으므로, 정확히 같은지가 아니라 "58개 이상"인지와 커스텀 전량 포함 여부를 본다.
    all_tool_names = {tool.name for tool in sps_harness_server.mcp._tool_manager.list_tools()}
    custom_names: set[str] = set()
    for profile in EXPECTED_COUNTS:
        server = sps_harness_server.PROFILE_SERVERS[profile]
        custom_names |= {tool.name for tool in server._tool_manager.list_tools()}

    missing = sorted(custom_names - all_tool_names)
    print(f"[{'OK' if not missing else 'MISMATCH'}] /mcp      커스텀 {len(custom_names)}개 중 "
          f"누락 {len(missing)}개 (전체 노출 {len(all_tool_names)}개)")
    if missing:
        failures.append(f"/mcp 누락: {missing}")

    # 3) 제거한 중복 별칭 3종이 어느 서버에도 되살아나지 않았는지 확인한다.
    for removed in ("git_add", "git_stage_delete", "mongodb_delete_backup"):
        if removed in all_tool_names or removed in custom_names:
            print(f"[MISMATCH] 제거된 중복 도구가 다시 노출됨: {removed}")
            failures.append(f"중복 부활: {removed}")
    if not failures:
        print("[OK]      제거된 중복 별칭 3종 모두 미노출")

    if failures:
        print("\n검증 실패:")
        for line in failures:
            print(f"  - {line}")
        return 1

    print("\n검증 성공: 프로파일 분리 매핑이 런타임 등록 결과와 일치합니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
