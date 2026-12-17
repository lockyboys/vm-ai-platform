"""일반 영상 입력, 서비스별 경계 및 동의 규칙. 인터넷과 유료 모델을 사용하지 않는다."""
import pytest

from haness.video_agent.request import batch


def test_mixed_sources():
    plan = batch(["https://youtu.be/jNQXAC9IVRw", "uploads/촬영 영상.MKV",
                  "https://example.org/movie.mp4?token=private", "uploads/촬영 영상.MKV"])
    assert plan["kinds"] == ["youtube", "upload", "https"]
    assert plan["duplicates"] == 1 and "private" not in str(plan)
    assert plan["ids"][0] == "jNQXAC9IVRw"


@pytest.mark.parametrize("bad", ["uploads/../secret.mp4", "/etc/a.mp4",
    "https://127.0.0.1/a.mp4", "http://example.org/a.mp4", "https://user@example.org/a.mp4",
    "https://[::1]/a.mp4", "uploads/fake.txt", "file:///tmp/media.mp4"])
def test_reject_unsafe_source(bad):
    with pytest.raises(ValueError):
        batch([bad])


@pytest.mark.parametrize("uri", ["uploads/sample.avi", "https://example.org/film.webm"])
def test_media_consent(uri):
    with pytest.raises(PermissionError):
        batch([uri], dry_run=False)
    with pytest.raises(PermissionError):
        batch([uri], dry_run=False, media_authorized=True)


def test_no_private_dns(monkeypatch):
    from haness.video_agent import source
    monkeypatch.setattr(source.socket, "getaddrinfo",
        lambda *a, **kw: [(2, 1, 6, "", ("10.0.0.2", 443))])
    with pytest.raises(ValueError):
        source.public_address("example.org")


@pytest.mark.parametrize("filename", ["clip.avi", "clip.ts"])
def test_short_silent_upload(tmp_path, monkeypatch, filename):
    # 사용 가능한 환경에서 실제 컨테이너 판독과 무음 처리를 확인한다.
    import shutil
    import subprocess
    if not all(shutil.which(x) for x in ("ffmpeg", "ffprobe")):
        pytest.skip("FFmpeg 필요")
    import config
    from haness.video_agent import source
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    path = tmp_path / "uploads" / filename
    path.parent.mkdir()
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                    "color=size=64x64:rate=5", "-t", "0.4", str(path)], check=True)
    with source.prepare_media("uploads/" + filename) as video:
        assert not video["has_audio"] and video["video_hash"]

    # 네트워크에 전송하지 않고 실제 그래프와 FFmpeg가 만든 JPEG까지 검사한다.
    import sys
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    client = MagicMock()
    create = client.return_value.__enter__.return_value.chat.completions.create
    create.return_value.choices = [SimpleNamespace(message=SimpleNamespace(content="무음 영상"))]
    monkeypatch.setitem(sys.modules, "openai", SimpleNamespace(OpenAI=client))
    result = batch(["uploads/" + filename], dry_run=False, media_authorized=True,
                   external_api_consent=True)["results"][0]
    assert result["status"] == "ok" and result["scope"] == "frames_only", result
    frame = create.call_args.kwargs["messages"][0]["content"][1]
    assert frame["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert path.is_file()
