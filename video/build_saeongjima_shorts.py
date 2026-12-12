#!/usr/bin/env python3
"""
새옹지마 (塞翁之馬) 30초 9:16 유튜브 쇼츠 자동 동기화·합성 스크립트
- 기능 1: 0~10s, 10~20s, 20~30s 3개 클립(part1.mp4~part3.mp4)을 정확히 10.0초씩 정규화(30fps, 1080x1920)하여 싱크 일치 병합
- 기능 2: (대안 모드) 20장 이미지(cut_01.png~cut_20.png)를 컷당 1.5초씩 총 30.0초 영상으로 병합
- 기능 3: 한국어 남성 TTS 나레이션(edge-tts: ko-KR-InJoonNeural) 자동 생성 및 구간별 싱크 매칭
- 기능 4: 유튜브 쇼츠 UI 안전영역(하단 20%·우측 15% 회피) ASS 자막 번인(Burn-in)
- 기능 5: BGM -20dB 덕킹 믹싱 및 유튜브 호환 H.264 / AAC / yuv420p / faststart 인코딩
"""

import asyncio
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR / "saeongjima_build"
CLIPS_DIR = BASE_DIR / "clips"      # /data/vm_project/video/clips/part1.mp4 ~ part3.mp4
IMAGES_DIR = BASE_DIR / "images"    # /data/vm_project/video/images/cut_01.png ~ cut_20.png
BGM_PATH = BASE_DIR / "bgm.mp3"     # /data/vm_project/video/bgm.mp3
OUTPUT_MP4 = BASE_DIR / "saeongjima_shorts_final_30s.mp4"

SCENES = [
    (1,  0.0,  1.5, "아끼던 말이 국경을 넘어 사라졌습니다.", "아끼던 말이 사라졌다?!"),
    (2,  1.5,  3.0, "모두가 불행이라 말했죠.", "모두가 불행이라 했다"),
    (3,  3.0,  4.5, "아깝게 말을 잃으셨군요.", "“아깝게 말을 잃었군요”"),
    (4,  4.5,  6.0, "하지만 노인은 담담했습니다.", "하지만 노인은 담담했다"),
    (5,  6.0,  7.5, "며칠 뒤, 놀라운 일이 벌어집니다.", "며칠 뒤, 놀라운 일이!"),
    (6,  7.5,  9.0, "도망쳤던 말이 준마를 데려온 것이죠.", "준마를 데려온 말?!"),
    (7,  9.0, 10.5, "마을 사람들은 부럽다며 수군댔죠.", "“정말 큰 복이 왔네요!”"),
    (8, 10.5, 12.0, "노인은 또 한 번 고개를 끄덕였습니다.", "노인은 고개만 끄덕였다"),
    (9, 12.0, 13.5, "아들은 준마를 길들이려 달렸습니다.", "준마를 타는 아들"),
    (10, 13.5, 15.0, "그 순간, 말발굽이 걸려 넘어지며", "말발굽이 걸려 흔들리고"),
    (11, 15.0, 16.5, "아들이 말에서 떨어져 다리가 부러집니다.", "말에서 떨어져 부상?!"),
    (12, 16.5, 18.0, "또다시 찾아온 갑작스러운 불행.", "또다시 찾아온 불행"),
    (13, 18.0, 19.5, "사람들은 안타까워하며 혀를 찼죠.", "“하필 다리를 다치다니…”"),
    (14, 19.5, 21.0, "그때, 북쪽에서 전쟁 소식이 전해집니다.", "그때, 전쟁 소식이!"),
    (15, 21.0, 22.5, "나라의 모든 젊은이들이 징집되었죠.", "젊은이들이 징집되었다"),
    (16, 22.5, 24.0, "다리를 다친 아들은 전쟁터에 가지 않았습니다.", "다친 덕분에 전쟁을 피하다"),
    (17, 24.0, 25.5, "기쁨과 슬픔은 늘 맞물려 흘러갑니다.", "기쁨과 슬픔은 맞물려 흐른다"),
    (18, 25.5, 27.0, "섣불리 단정할 수 없는 인생의 흐름.", "단정할 수 없는 인생"),
    (19, 27.0, 28.5, "인생의 길흉화복은 예측하기 어렵습니다.", "인생의 길흉화복은 예측 불가"),
    (20, 28.5, 30.0, "새옹지마, 오늘도 담담하게.", "새옹지마 (塞翁之馬)"),
]

WORK_DIR = Path("saeongjima_build")
CLIPS_DIR = Path("clips")     # part1.mp4 (0~10s), part2.mp4 (10~20s), part3.mp4 (20~30s)
IMAGES_DIR = Path("images")   # cut_01.png ~ cut_20.png (클립 대신 20장 이미지 사용 시)
BGM_PATH = Path("bgm.mp3")    # 선택 사항: 배경음악 파일 경로
OUTPUT_MP4 = Path("saeongjima_shorts_final_30s.mp4")


def run_cmd(cmd: list[str]) -> None:
    print("[RUN]", " ".join(cmd))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed:\n{res.stderr}")


def format_ass_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass_subtitles(ass_path: Path) -> None:
    """유튜브 쇼츠 UI(하단 20%, 우측 15%)를 피한 중앙 하단 안전영역 ASS 자막 생성"""
    header = """[Script Info]
Title: Saeongjima Shorts
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: SafeZone,NanumGothic,64,&H00FFFFFF,&H000000FF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,90,180,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header.strip()]
    for _, start, end, _, caption in SCENES:
        lines.append(
            f"Dialogue: 0,{format_ass_time(start)},{format_ass_time(end)},SafeZone,,0,0,0,,{caption}"
        )
    ass_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


async def generate_tts_track(narration_wav: Path) -> None:
    """각 컷(1.5초) 타임슬롯에 정확히 맞춰 한국어 남성 TTS 생성 및 합성"""
    try:
        import edge_tts
    except ImportError as exc:
        raise RuntimeError("edge-tts가 필요합니다: pip install edge-tts") from exc

    tts_dir = WORK_DIR / "tts_cuts"
    tts_dir.mkdir(parents=True, exist_ok=True)

    filter_parts = []
    inputs = []

    for idx, start, end, narration, _ in SCENES:
        raw_mp3 = tts_dir / f"cut_{idx:02d}.mp3"
        communicate = edge_tts.Communicate(
            text=narration,
            voice="ko-KR-InJoonNeural",
            rate="+12%",
        )
        await communicate.save(str(raw_mp3))

        delay_ms = int(round(start * 1000))
        inputs.extend(["-i", str(raw_mp3)])
        filter_parts.append(
            f"[{idx-1}:a]aresample=48000,adelay={delay_ms}|{delay_ms}[a{idx}]"
        )

    mix_labels = "".join(f"[a{i}]" for i in range(1, len(SCENES) + 1))
    filter_complex = (
        ";".join(filter_parts)
        + f";{mix_labels}amix=inputs={len(SCENES)}:normalize=0,apad=whole_dur=30[outa]"
    )

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[outa]",
        "-t", "30.0",
        "-ar", "48000",
        "-ac", "2",
        str(narration_wav),
    ]
    run_cmd(cmd)


def normalize_video_from_clips(merged_video: Path) -> None:
    """0~10s, 10~20s, 20~30s 3개 클립을 각각 정확히 10.0초(30fps, 1080x1920)로 맞춰 병합"""
    part_files = [CLIPS_DIR / f"part{i}.mp4" for i in (1, 2, 3)]
    for pf in part_files:
        if not pf.exists():
            raise FileNotFoundError(f"클립 파일이 없습니다: {pf}")

    norm_parts = []
    for i, pf in enumerate(part_files, start=1):
        out_part = WORK_DIR / f"norm_part{i}.mp4"
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(pf)
            ],
            capture_output=True, text=True, check=True
        )
        src_dur = float(probe.stdout.strip())
        pts_factor = 10.0 / max(src_dur, 0.1)

        vf = (
            f"setpts={pts_factor:.6f}*PTS,"
            "scale=1080:1920:force_original_aspect_ratio=increase,"
            "crop=1080:1920,fps=30,format=yuv420p"
        )
        run_cmd([
            "ffmpeg", "-y", "-i", str(pf),
            "-an", "-vf", vf,
            "-t", "10.0",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            str(out_part)
        ])
        norm_parts.append(out_part)

    concat_txt = WORK_DIR / "clips_concat.txt"
    concat_txt.write_text(
        "\n".join(f"file '{p.resolve()}'" for p in norm_parts) + "\n",
        encoding="utf-8"
    )
    run_cmd([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        str(merged_video)
    ])


def normalize_video_from_images(merged_video: Path) -> None:
    """대안 모드: 20장 이미지(cut_01.png~cut_20.png)를 각 1.5초씩 정확히 30.0초 영상으로 생성"""
    lines = []
    for idx in range(1, 21):
        img = (IMAGES_DIR / f"cut_{idx:02d}.png").resolve()
        if not img.exists():
            raise FileNotFoundError(f"이미지 파일이 없습니다: {img}")
        lines.append(f"file '{img}'")
        lines.append("duration 1.5")
    lines.append(f"file '{(IMAGES_DIR / 'cut_20.png').resolve()}'")

    concat_txt = WORK_DIR / "images_concat.txt"
    concat_txt.write_text("\n".join(lines) + "\n", encoding="utf-8")

    run_cmd([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p",
        "-t", "30.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        str(merged_video)
    ])


def final_mux_and_encode(merged_video: Path, narration_wav: Path, ass_path: Path) -> None:
    """자막 번인 + 나레이션/BGM(-20dB 덕킹) 믹싱 + 유튜브 호환 MP4 최종 인코딩"""
    ass_escaped = str(ass_path).replace("\\", "/").replace(":", "\\:")

    if BGM_PATH.exists():
        audio_filter = (
            "[1:a]volume=1.0[narr];"
            "[2:a]aloop=loop=-1:size=2e+09,atrim=0:30,volume=-20dB[bgm];"
            "[narr][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
        )
        cmd = [
            "ffmpeg", "-y",
            "-i", str(merged_video),
            "-i", str(narration_wav),
            "-i", str(BGM_PATH),
            "-vf", f"ass='{ass_escaped}'",
            "-filter_complex", audio_filter,
            "-map", "0:v", "-map", "[aout]",
            "-t", "30.0",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            str(OUTPUT_MP4)
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", str(merged_video),
            "-i", str(narration_wav),
            "-vf", f"ass='{ass_escaped}'",
            "-map", "0:v", "-map", "1:a",
            "-t", "30.0",
            "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
            "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart",
            str(OUTPUT_MP4)
        ]

    run_cmd(cmd)


async def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    merged_video = WORK_DIR / "merged_30s_nosub.mp4"
    narration_wav = WORK_DIR / "narration_30s.wav"
    ass_path = WORK_DIR / "subtitles_safezone.ass"

    if (CLIPS_DIR / "part1.mp4").exists():
        print(">>> [모드 1] 0~10초, 10~20초, 20~30초 3개 영상 클립 정규화 병합 시작")
        normalize_video_from_clips(merged_video)
    else:
        print(">>> [모드 2] 20장 이미지 시퀀스(컷당 1.5초 = 30.0초) 병합 시작")
        normalize_video_from_images(merged_video)

    print(">>> 안전영역 ASS 자막 생성 중...")
    build_ass_subtitles(ass_path)

    print(">>> 한국어 남성 TTS 나레이션(30초 타임슬롯 동기화) 생성 중...")
    await generate_tts_track(narration_wav)

    print(">>> 최종 영상/자막/오디오 인코딩 중 (H.264 + AAC + yuv420p + faststart)...")
    final_mux_and_encode(merged_video, narration_wav, ass_path)
    print(f">>> 완료! 출력 파일: {OUTPUT_MP4.resolve()}")


if __name__ == "__main__":
    asyncio.run(main())