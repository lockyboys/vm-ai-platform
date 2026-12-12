"""보고서 JSON을 짧게 요약해 출력한다(토큰 절약용, 재사용 도구).

stdin JSON: {"path": "프로젝트 기준 경로", "max_chars": 값 하나당 최대 글자 수(기본 300)}
- dict/list를 재귀로 돌며 '키 경로: 앞부분 글자' 형태로 출력한다.
- 긴 문자열은 앞뒤만 보여 준다(도구 호출 흔적·오류 끝부분 확인용).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # /data/vm_project


def walk(node, prefix, limit, out):
    """node를 재귀로 돌며 요약 줄을 out에 쌓는다."""
    if isinstance(node, dict):
        for key, value in node.items():
            walk(value, f"{prefix}.{key}" if prefix else str(key), limit, out)
    elif isinstance(node, list):
        out.append(f"{prefix}: list[{len(node)}]")
        for i, value in enumerate(node[:30]):  # 너무 긴 목록은 앞 30개만
            walk(value, f"{prefix}[{i}]", limit, out)
    else:
        text = str(node).replace("\n", "⏎")
        if len(text) > limit:
            half = limit // 2
            text = f"{text[:half]} …({len(text)}자)… {text[-half:]}"
        out.append(f"{prefix}: {text}")


def main():
    req = json.loads(sys.stdin.read() or "{}")
    path = (ROOT / req["path"]).resolve()
    if ROOT not in path.parents:  # 프로젝트 밖 파일은 읽지 않는다
        raise SystemExit("path must be inside project")
    out = []
    walk(json.loads(path.read_text(encoding="utf-8")), "", int(req.get("max_chars", 300)), out)
    print("\n".join(out))


if __name__ == "__main__":
    main()
