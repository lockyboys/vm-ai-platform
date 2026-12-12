"""노트북 Ollama 터널(127.0.0.1:11435) 상태 확인 스크립트.

읽기 전용으로 동작한다. curl 대신 표준 라이브러리 urllib로
/api/ps(올라간 모델)와 /api/tags(설치된 모델)를 조회해 출력한다.
값을 바꾸거나 모델을 내리지 않는다.
"""
import json
import sys
import urllib.request

# 조회할 터널 주소. 인자로 바꿀 수 있다 (기본: 노트북 역터널).
BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:11435"


def get(path: str) -> object:
    """BASE+path 를 GET 해서 JSON으로 돌려준다. 실패하면 오류 문자열."""
    try:
        with urllib.request.urlopen(BASE + path, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # 연결 실패도 그대로 보고한다
        return f"ERROR {type(exc).__name__}: {exc}"


def main() -> None:
    """올라간 모델(ps)과 설치 모델(tags) 요약을 출력한다."""
    ps = get("/api/ps")
    tags = get("/api/tags")
    out = {"base": BASE}
    if isinstance(ps, dict):
        out["loaded"] = [
            {"name": m.get("name"), "size_vram": m.get("size_vram"), "size": m.get("size")}
            for m in ps.get("models", [])
        ]
    else:
        out["loaded"] = ps
    if isinstance(tags, dict):
        out["installed"] = [
            {"name": m.get("name"), "size": m.get("size"),
             "param": (m.get("details") or {}).get("parameter_size")}
            for m in tags.get("models", [])
        ]
    else:
        out["installed"] = tags
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
