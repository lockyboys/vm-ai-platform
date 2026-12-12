# MCP Python SDK v2 (프로토콜 2026-07-28) 마이그레이션 영향도 조사

- **조사 일시:** 2026-12-12 18:54 KST
- **조사자:** Claude (SPS Harness MCP 연결, `/mcp` all 프로파일)
- **성격:** 읽기 전용 조사. **코드는 한 줄도 변경하지 않음.**
- **결론 요약:** 지금 올리면 운영 서버가 깨진다. 별도 브랜치에서 독립 과제로 진행할 것.

---

## 1. 문제 현상과 확정된 원인

### 1.1 증상

Gemini/Claude 커넥터에서 `https://subprime-glowworm-mundane.ngrok-free.dev/mcp/db` 를
새 커넥터로 등록하려 하면 실패한다.

> SPS Gemini DB 로그인 서비스에 등록하지 못했습니다. ... 참조 코드: ofid_097504caddc0964d

### 1.2 서버 로그 (journalctl -u sps-harness, 2026-12-12 18:45~18:47)

```
mcp_streamable_http_4xx diagnostics={
  "path": "/mcp",
  "rpc_method": "server/discover",
  "mcp_protocol_version": "2026-07-28",
  "has_authorization": true,
  "status": 400
}
INFO: "POST /mcp HTTP/1.1" 400 Bad Request
```

### 1.3 로그 해석 (추측이 아니라 로그가 직접 말하는 것)

| 관측 | 의미 |
| :--- | :--- |
| `POST /register` 호출이 로그에 **없음** | OAuth 동적 등록 단계까지 가지도 못함 → **OAuth 문제가 아님** |
| `"has_authorization": true` | 인증 토큰은 이미 붙어 있었음 |
| `"path": "/mcp"` | 요청이 `/mcp/db`가 아니라 루트 `/mcp`로 감 (디스커버리 단계) |
| `"rpc_method": "server/discover"` | MCP 2026-07-28에서 **신설된 필수 메서드** |
| `status: 400` | 설치된 SDK가 그 메서드를 모름 |

### 1.4 근거 (웹 확인, 2026-12-12)

- MCP 2026-07-28 리비전은 `initialize` 핸드셰이크와 프로토콜 레벨 세션을 제거하고,
  버전·capability를 요청별 `_meta`로 옮기면서 **필수 `server/discover` 메서드를 추가**했다.
- `server/discover`는 세션 없이(Mcp-Session-Id 없이) `initialize` 이전에 응답하는
  sessionless capability discovery 메서드다 (SEP-2575).
- 이를 지원하는 Python SDK는 **v2.0.0 이상**이며, v2는 동일 서버에서 2025년대 구 클라이언트도
  함께 서비스한다. `pip install mcp` 는 이제 2.x를 설치하고 1.x는 유지보수 전용이다.

### 1.5 현재 환경

| 항목 | 값 |
| :--- | :--- |
| 설치된 SDK | **mcp 1.28.1** (v1 계열) |
| 서버 코드 내 `server/discover` 처리 | **없음** (grep 결과 0건) |
| 서버 코드 내 `2026-07-28` 문자열 | **없음** (grep 결과 0건) |

**중요:** `/mcp/db` 만의 문제가 아니다. `/mcp` 를 **새로** 등록해도 동일하게 실패한다.
현재 살아 있는 연결은 이미 등록을 마친 기존 세션이기 때문에 동작하는 것뿐이다.

---

## 2. 마이그레이션 영향 범위 (현행 파일만, 백업·스냅샷 제외)

### 2.1 `FastMCP` 직접 의존 — v2에서 `MCPServer`로 이름이 바뀜

| 파일 | 줄 | 용도 |
| :--- | :---: | :--- |
| `harness/mcp/server_factory.py` | 19 | 프로파일 서버 생성 (`FastMCP(...)`, `AuthSettings`, `ClientRegistrationOptions`) |
| `harness/mcp/sps_harness_server.py` | 41 | 루트 서버 생성, `_CombinedMcpHttpApp` |
| `harness/mcp/tool_registry.py` | 14 | 타입 힌트 및 도구 등록 |
| ~~`harness/mcp/mcp_harness_server.py`~~ | 15 | **비현역 확정 — 범위 제외** (2026-12-12 검증: 프로젝트 내 import 0건, `/etc/systemd/system/` 참조 0건, 실행 프로세스 0개) |
| `harness/tests/test_oauth_http.py` | 10 | OAuth HTTP 테스트 |

### 2.2 SDK 내부 API `_tool_manager` 의존 — v2에서 보장되지 않음

| 파일 | 건수 | 비고 |
| :--- | :---: | :--- |
| `harness/tests/test_server_tool_catalog.py` | 6 | 도구 카탈로그 검증 |
| `harness/tests/test_multi_server_split.py` | 2 | 프로파일 분리 검증 |
| `tests/test_admin_scope_guard.py` | 2 | Admin 가드 등록 검증 |
| `FastAPI/LangGraph/Agent_Import_PFDs/check_mcp_profile_tool_counts_20261212.py` | 3 | 런타임 도구 수 점검 |

### 2.3 그 밖에 확인이 필요한 부분

| 항목 | 상태 |
| :--- | :--- |
| `streamable_http_app()` / `sse_app()` 호출 (`_CombinedMcpHttpApp`) | v2에서 동일 API인지 **미확인** |
| `OAuthClientInformationFull` 등 SDK OAuth 타입 (`oauth_provider.py`) | v2 경로 변경 여부 **미확인** |
| Tasks 확장 (`submit_pytest_job`, `pytest_job_status`가 SDK Tasks를 쓰는지) | SDK v2.0.0에는 Tasks 확장 미포함 → **확인 필요** |
| SSE 레거시 트랜스포트 | 2026-07-28에서 구 트랜스포트 deprecate → 영향 **미확인** |

---

## 3. 권고 (우선순위순)

1. **지금 당장은 올리지 않는다.** `/mcp`(58개) 연결로 모든 기능을 쓸 수 있고 손실이 없다.
2. 업그레이드는 **별도 브랜치의 독립 과제**로 진행한다. 최소 순서:
   1. `mcp_harness_server.py`가 현역인지 먼저 판정 (사용 중이 아니면 범위에서 제외)
   2. 테스트의 `_tool_manager` 직접 접근을 공개 API로 교체 (v1에서도 동작하도록 선행)
   3. 가상환경 사본에 `mcp>=2` 설치 후 import 오류부터 수집
   4. `server_factory.py` → `tool_registry.py` → `sps_harness_server.py` 순으로 교체
   5. 전 테스트 통과 후에야 운영 서비스 재시작
3. 분리 연결(`/mcp/dev` 등)이 급하면, 커넥터 쪽에서 구 프로토콜(2025-11-25)로 협상되는
   클라이언트를 쓸 수 있는지 확인한다. Gemini 커넥터의 버전 고정 지원 여부는 **미확인**.

---

## 4. 이 조사에서 하지 않은 것

- `config.py` 등 어떤 설정 파일도 수정하지 않았다.
- `pip install`·`pip upgrade`를 실행하지 않았다.
- 서비스를 재시작하지 않았다.
- 백업 파일(`*_BACKUP_*.py`)과 스냅샷은 영향 범위에서 제외했다(원본 보존 원칙).
