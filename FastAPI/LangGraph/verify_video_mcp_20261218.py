"""실행 중인 SPS MCP 영상 도구만 점검한다. --preview는 통신만 점검하고 기본 실행은 합성 화면만 한 번 분석한다."""
import asyncio
import json
import sys
import tempfile
import subprocess
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from common.auth import CommonAuth

NAME = "analyze_youtube_batch"


async def check(profile, token, clip, visual):
    """인증값은 로컬 연결에만 사용하고 출력하지 않는다."""
    url = "http://127.0.0.1:8000/mcp" + profile
    headers = {"Authorization": "Bearer " + token}
    async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=45) as http:
        async with streamable_http_client(url, http_client=http) as (rx, tx, _):
            async with ClientSession(rx, tx) as client:
                await client.initialize()
                names = [t.name for t in (await client.list_tools()).tools]
                print(json.dumps({"route": profile or "/mcp", "count": len(names),
                                  "matches": names.count(NAME)}), flush=True)
                if names.count(NAME) != 1:
                    raise RuntimeError("등록 목록 오류")
                result = await client.call_tool(NAME, {"urls": [clip], "dry_run": True})
                if result.isError or json.loads(result.content[0].text).get("kinds") != ["upload"]:
                    raise RuntimeError("dry-run 실패")
                print("dry-run OK", flush=True)
                if visual:
                    response = await client.call_tool(NAME, {
                        "urls": [clip], "visual": True, "media_authorized": True,
                        "external_api_consent": True, "dry_run": False})
                    if response.isError:
                        raise RuntimeError("분석 호출 실패")
                    item = json.loads(response.content[0].text)["results"][0]
                    print(json.dumps({k: item.get(k) for k in (
                        "status", "scope", "failed_stage", "error", "vision_result"
                    )}, ensure_ascii=False), flush=True)
                    if item["status"] != "ok" or item["scope"] != "frames_only":
                        raise RuntimeError("화면 분석 미완료")


async def main():
    load_dotenv(ROOT / ".env")
    token = CommonAuth().issue_access_token("jeaje")
    visual = '--preview' not in sys.argv
    # 사용자가 올린 파일은 열지 않고 새 임시 폴더만 사용한다.
    with tempfile.TemporaryDirectory(dir=ROOT / "uploads") as folder:
        path = Path(folder) / "silent.mp4"
        if visual:
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
                            "-i", "color=red:size=320x180:rate=5:duration=4",
                            "-f", "lavfi", "-i", "color=blue:size=320x180:rate=5:duration=4",
                            "-filter_complex", "concat=n=2:v=1:a=0", "-an",
                            "-c:v", "mpeg4", str(path)], check=True, timeout=15)
        clip = str(path.relative_to(ROOT))
        await check("", token, clip, False)
        await check("/ops", token, clip, visual)


if __name__ == "__main__":
    # 동기식 MCP 요청이 종료된 뒤 같은 서버가 검증 요청을 처리하도록 분리한다.
    if "--worker" in sys.argv:
        try:
            asyncio.run(asyncio.wait_for(main(), timeout=135))
            print("DONE")
        except Exception as exc:
            while isinstance(exc, BaseExceptionGroup):
                exc = exc.exceptions[0]
            print("FAILED", type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", None))
    else:
        import uuid
        report = ROOT / "harness" / "memory" / ("video_probe_" + uuid.uuid4().hex + ".txt")
        with report.open("x", encoding="utf-8") as out:
            child = subprocess.Popen(
                [sys.executable, "-u", __file__, "--worker", *sys.argv[1:]],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                start_new_session=True, cwd=ROOT)
        print(json.dumps({"report": str(report.relative_to(ROOT)), "pid": child.pid}))
