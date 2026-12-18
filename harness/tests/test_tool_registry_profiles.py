"""MCP 서버 프로파일 분리(dev / db / ops / all) 매핑을 고정하는 회귀 테스트.

이 테스트가 지키려는 것
----------------------
`harness/mcp/tool_registry.py`의 프로파일 매핑은 "어떤 MCP 서버에 어떤 도구가
노출되는가"를 결정하는 단일 원천이다. 여기에 도구가 조용히 추가되거나 빠지면
다음 사고가 난다.

1. 중복 노출 : 같은 도구가 두 프로파일에 들어가면 LLM이 어느 서버를 쓸지 혼동한다.
2. 가드 누락 : 파괴적 도구(ADMIN_TOOL_NAMES)가 관리자 scope 가드 없이 등록된다.
3. 감사 누락 : 소스 수정 도구(SOURCE_AUDIT_TASK_TYPES)가 감사 기록 없이 등록된다.
4. 중복 도구 부활 : 2026-12 정리에서 제거한 별칭 3종이 되살아난다.

`tool_registry._validate_registry_integrity()`가 기동 시점에 1~3을 검사하지만,
그 검사는 "집합으로서 올바른가"만 보고 **프로파일별 정확한 개수**와 **제거된
도구의 부재**는 보지 않는다. 그 빈틈을 이 테스트가 메운다.
"""

from __future__ import annotations

import pytest

from harness.mcp.scope_guard import ADMIN_TOOL_NAMES
from harness.mcp.source_audit import SOURCE_AUDIT_TASK_TYPES
from harness.mcp.tool_registry import (
    PROFILE_TOOL_SPECS,
    register_profile_tools,
    wrap_tool_for_registration,
)

# 2026-12 정리에서 확정한 프로파일별 도구 수.
# 값을 바꾸려면 설계 문서(MCP 3건으로 분할)와 함께 갱신할 것.
EXPECTED_PROFILE_SIZES = {
    "dev": 29,  # Git·소스·테스트·리뷰·체크포인트
    "db": 26,  # Repository·Verified SQL·MongoDB·백업
    "ops": 5,  # 운영 진단·크롤러·장기 메모리·영상 및 음성 분석
}

# 통합 도구로 흡수되어 MCP 노출에서 제거한 별칭 3종.
# 되살아나면 LLM 쪽에 중복 도구가 다시 보이므로 반드시 실패해야 한다.
REMOVED_DUPLICATE_TOOL_NAMES = (
    "git_add",  # git_stage_manage(action="stage")로 통합
    "git_stage_delete",  # git_stage_manage(action="stage_delete")로 통합
    "mongodb_delete_backup",  # mongodb_backup_delete와 100% 호환 별칭
)


def _names(profile: str) -> list[str]:
    """해당 프로파일에 등록 예정인 도구 이름 목록을 등록 순서대로 돌려준다."""
    return [name for name, _ in PROFILE_TOOL_SPECS[profile]]


@pytest.mark.parametrize(("profile", "expected"), sorted(EXPECTED_PROFILE_SIZES.items()))
def test_each_profile_exposes_the_agreed_tool_count(profile: str, expected: int) -> None:
    """프로파일별 도구 수가 설계와 정확히 일치해야 한다(무단 추가·삭제 차단)."""
    assert len(PROFILE_TOOL_SPECS[profile]) == expected


def test_all_profile_is_the_exact_union_of_the_three_split_profiles() -> None:
    """호환용 all(/mcp)은 dev+db+ops 합집합이어야 하고 총 60개여야 한다."""
    split_total = sum(EXPECTED_PROFILE_SIZES.values())
    assert split_total == 60

    all_names = _names("all")
    assert len(all_names) == split_total
    # 합집합 크기가 같다는 것은 곧 프로파일 간 중복이 없다는 뜻이다.
    assert set(all_names) == set(_names("dev")) | set(_names("db")) | set(_names("ops"))


def test_no_tool_name_is_registered_twice_inside_one_profile() -> None:
    """한 프로파일 안에서 같은 이름이 두 번 등록되면 FastMCP 등록이 덮어써진다."""
    for profile in PROFILE_TOOL_SPECS:
        names = _names(profile)
        duplicates = sorted({name for name in names if names.count(name) > 1})
        assert duplicates == [], f"{profile} 프로파일에 중복 도구: {duplicates}"


@pytest.mark.parametrize("removed_name", REMOVED_DUPLICATE_TOOL_NAMES)
def test_removed_duplicate_tools_never_come_back(removed_name: str) -> None:
    """제거한 중복 별칭 3종은 어떤 프로파일에도 다시 나타나면 안 된다."""
    assert removed_name not in set(_names("all"))


def test_admin_tools_get_the_admin_scope_guard_at_registration() -> None:
    """파괴적 도구 5종은 등록 래핑을 거치면 관리자 가드 표시가 붙어야 한다."""
    spec_by_name = {name: func for name, func in PROFILE_TOOL_SPECS["all"]}

    for name in sorted(ADMIN_TOOL_NAMES):
        assert name in spec_by_name, f"ADMIN_TOOL_NAMES의 {name}이(가) 레지스트리에 없다"
        wrapped = wrap_tool_for_registration(name, spec_by_name[name])
        assert getattr(wrapped, "_sps_admin_scope_wrapped", False) is True, name


def test_source_audit_tools_are_all_in_dev_and_get_the_audit_wrapper() -> None:
    """감사 대상 6종은 전부 dev 프로파일에 있고 감사 래퍼가 붙어야 한다.

    db·ops 프로파일에 감사 대상이 섞이면 그 서버에도 감사 래퍼 의존성이 생긴다.
    """
    dev_specs = {name: func for name, func in PROFILE_TOOL_SPECS["dev"]}

    for name in sorted(SOURCE_AUDIT_TASK_TYPES):
        assert name in dev_specs, f"감사 대상 {name}이(가) dev 프로파일에 없다"
        wrapped = wrap_tool_for_registration(name, dev_specs[name])
        assert getattr(wrapped, "_sps_source_audit_wrapped", False) is True, name


def test_unknown_profile_is_rejected_before_any_registration() -> None:
    """오타 난 프로파일 이름은 등록을 시작하기 전에 ValueError로 막아야 한다.

    server 인자를 None으로 넘겨도 예외가 나야 한다는 것은, 이름 검증이
    FastMCP 등록보다 먼저 일어난다는 뜻이다(부분 등록 상태를 남기지 않는다).
    """
    with pytest.raises(ValueError, match="Unknown MCP server profile"):
        register_profile_tools(None, "devv")  # type: ignore[arg-type]
