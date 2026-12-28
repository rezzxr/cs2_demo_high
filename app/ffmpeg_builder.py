"""FFmpeg discovery, NVENC/x264 selection, capture, and optional FX command builder."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import ROOT_DIR


def find_ffmpeg() -> str | None:
    """Locate ffmpeg in PATH or local bin/ffmpeg.exe."""
    in_path = shutil.which("ffmpeg")
    if in_path:
        return in_path
    for candidate in (
        ROOT_DIR / "bin" / "ffmpeg.exe",
        ROOT_DIR / "bin" / "ffmpeg",
    ):
        if candidate.exists() and candidate.is_file():
            return str(candidate)
    return None


def probe_nvenc(ffmpeg_path: str | None = None) -> bool:
    """Return True if h264_nvenc encoder is available in the given ffmpeg binary."""
    exe = ffmpeg_path or find_ffmpeg()
    if not exe:
        return False
    try:
        proc = subprocess.run(
            [exe, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return "h264_nvenc" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return False


EXCLUDED_AUDIO_KEYWORDS = ("mic", "microphone", "микрофон", "headset", "webcam")
PREFERRED_LOOPBACK_KEYWORDS = (
    "stereo mix",
    "стерео микшер",
    "virtual-audio-capturer",
    "vb-audio",
    "cable output",
)


def parse_dshow_audio_devices(output: str) -> str | None:
    """Pick the first loopback/system audio device from ffmpeg -list_devices output.

    Explicitly excludes microphones and headsets.
    """
    in_audio_section = False
    for line in output.splitlines():
        if "DirectShow audio devices" in line:
            in_audio_section = True
            continue
        if "DirectShow video devices" in line:
            in_audio_section = False
            continue
        if "(audio)" in line or in_audio_section:
            if "Alternative name" in line:
                continue
            m = re.search(r'"([^"]+)"', line)
            if not m:
                continue
            name = m.group(1)
            low = name.lower()
            if any(bad in low for bad in EXCLUDED_AUDIO_KEYWORDS):
                continue
            if any(good in low for good in PREFERRED_LOOPBACK_KEYWORDS):
                return name
    return None


def detect_dshow_audio_device(ffmpeg_path: str | None = None) -> str | None:
    """Detect a system/loopback DirectShow audio input device on Windows."""
    exe = ffmpeg_path or find_ffmpeg()
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        output = (proc.stderr or "") + "\n" + (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_dshow_audio_devices(output)


def choose_video_encoder(prefer_nvenc: bool = True, ffmpeg_path: str | None = None) -> str:
    """Select h264_nvenc when requested and available, else fall back to libx264."""
    if prefer_nvenc and probe_nvenc(ffmpeg_path):
        return "h264_nvenc"
    return "libx264"


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace(":", "\\:")
        .replace("'", "\\'")
        .replace("%", "\\%")
    )


def compute_speedramp_windows(
    kill_times_sec: list[float],
    threshold_sec: float = 2.2,
    return_before_sec: float = 0.7,
) -> list[tuple[float, float]]:
    """Return (start_sec, end_sec) intervals where speed should ramp up between kills."""
    if len(kill_times_sec) < 2:
        return []
    times = sorted(float(t) for t in kill_times_sec)
    windows: list[tuple[float, float]] = []
    for a, b in zip(times, times[1:]):
        gap = b - a
        if gap >= threshold_sec:
            r_start = a + 0.35
            r_end = b - return_before_sec
            if r_end > r_start + 0.2:
                windows.append((round(r_start, 3), round(r_end, 3)))
    return windows


def build_capture_command(
    output_path: str | Path,
    *,
    duration_sec: float | None = 10.0,
    input_width: int = 1920,
    input_height: int = 1080,
    fps: int = 60,
    audio_device: str | None = None,
    ffmpeg_path: str | None = None,
    hwnd: int | None = None,
    window_title: str | None = "Counter-Strike 2",
) -> list[str]:
    """Build Windows gdigrab (+ optional DirectShow system audio) capture command.

    Prefers hwnd=<HWND> so capture works even when CS2 is occluded behind other windows.
    """
    exe = ffmpeg_path or find_ffmpeg() or "ffmpeg"
    cmd: list[str] = [
        exe,
        "-y",
        "-f", "gdigrab",
        "-framerate", str(int(fps)),
    ]
    if hwnd is not None and int(hwnd) > 0:
        cmd.extend(["-i", f"hwnd={int(hwnd)}"])
    elif window_title:
        cmd.extend([
            "-video_size", f"{int(input_width)}x{int(input_height)}",
            "-i", f"title={window_title}",
        ])
    else:
        cmd.extend([
            "-video_size", f"{int(input_width)}x{int(input_height)}",
            "-i", "desktop",
        ])

    if audio_device:
        cmd.extend(["-f", "dshow", "-i", f"audio={audio_device}"])

    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", f"{max(0.2, float(duration_sec)):.2f}"])

    cmd.extend([
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "16",
        "-pix_fmt", "yuv420p",
    ])
    if audio_device:
        cmd.extend(["-c:a", "aac", "-b:a", "192k"])
    cmd.append(str(output_path))
    return cmd


def _build_micro_zoom_filters(
    kill_times_sec: list[float],
    pulse_sec: float = 0.18,
) -> list[str]:
    """Build subtle 1.00 -> 1.06 -> 1.00 micro-zoom and contrast bump on exact kill timestamps."""
    if not kill_times_sec:
        return []
    enable_expr = "+".join(
        f"between(t,{max(0.0, t):.3f},{max(0.0, t) + pulse_sec:.3f})"
        for t in sorted(kill_times_sec)
    )
    return [
        f"eq=contrast=1.08:enable='{enable_expr}'",
        f"crop=iw/1.06:ih/1.06:(iw-iw/1.06)/2:(ih-ih/1.06)/2:enable='{enable_expr}'",
    ]


def build_video_filter(
    input_width: int = 1920,
    input_height: int = 1080,
    aspect_mode: str = "9:16",
    fps: int = 60,
    duration_sec: float | None = None,
    fade_sec: float = 0.25,
    overlay_text: str | None = None,
    *,
    fx_fade: bool = True,
    fx_color_grade: bool = False,
    fx_killfeed_crop: bool = False,
    fx_micro_zoom: bool = False,
    kill_times_sec: list[float] | None = None,
    fx_speedramp: bool = False,
    speedramp_threshold_sec: float = 2.2,
    speedramp_factor: float = 3.0,
) -> str:
    """Build the ffmpeg -filter_complex / -vf graph for 9:16 or 16:9 output.

    Properly handles stretched 4:3 inputs (e.g. 1280x960) by scaling to 16:9
    display proportions first so there are no black bars or squished geometry.
    """
    w = max(16, int(input_width))
    h = max(16, int(input_height))
    ratio = w / h
    is_stretched_4_3 = abs(ratio - (4.0 / 3.0)) < 0.08 or ratio < 1.5

    # Normalize stretched 4:3 to crisp 16:9 presentation with square pixels
    base_norm = "scale=1920:1080:flags=lanczos,setsar=1" if is_stretched_4_3 else "setsar=1"

    post_parts: list[str] = [f"fps={int(fps)}"]

    if fx_color_grade:
        post_parts.append("eq=contrast=1.06:saturation=1.12:brightness=0.01")

    if fx_micro_zoom and kill_times_sec:
        post_parts.extend(_build_micro_zoom_filters(kill_times_sec))

    if fx_speedramp and kill_times_sec:
        windows = compute_speedramp_windows(
            kill_times_sec, threshold_sec=speedramp_threshold_sec
        )
        if windows:
            cond = "+".join(f"between(T,{s:.3f},{e:.3f})" for s, e in windows)
            factor = max(1.5, min(4.0, float(speedramp_factor)))
            post_parts.append(
                f"setpts='if({cond},PTS/{factor:.2f},PTS)'"
            )

    if fx_fade and fade_sec > 0:
        post_parts.append(f"fade=t=in:st=0:d={fade_sec:.2f}")
        if duration_sec is not None and duration_sec > fade_sec * 2:
            fade_out_start = max(0.0, duration_sec - fade_sec)
            post_parts.append(f"fade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")

    if overlay_text:
        safe = _escape_drawtext(overlay_text)
        post_parts.append(
            f"drawtext=text='{safe}':fontcolor=white:fontsize=56:"
            f"x=(w-text_w)/2:y=96:box=1:boxcolor=black@0.45:boxborderw=18"
        )

    post = ",".join(post_parts)

    if aspect_mode == "16:9":
        chain = [base_norm, "scale=1920:1080:flags=lanczos", post]
        return ",".join(chain)

    # Default: 9:16 (1080x1920) vertical layout
    fg_crop = "crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale=1080:1920:flags=lanczos"
    if is_stretched_4_3:
        fg_crop = "crop=1080:1080:420:0,scale=1080:1080:flags=lanczos"

    if fx_killfeed_crop:
        # Split into 3 streams: blurred background, center crop, and top-right killfeed strip
        graph = (
            f"[0:v]{base_norm},split=3[bg_src][fg_src][kf_src];"
            f"[bg_src]scale=1080:1920:force_original_aspect_ratio=increase,"
            f"crop=1080:1920,boxblur=luma_radius=24:luma_power=2[bg];"
            f"[fg_src]{fg_crop}[fg];"
            f"[kf_src]crop=iw*0.36:ih*0.20:iw*0.63:ih*0.03,scale=920:-2[kf];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[base];"
            f"[base][kf]overlay=(W-w)/2:190,{post}[vout]"
        )
        return graph

    graph = (
        f"[0:v]{base_norm},split=2[bg_src][fg_src];"
        f"[bg_src]scale=1080:1920:force_original_aspect_ratio=increase,"
        f"crop=1080:1920,boxblur=luma_radius=24:luma_power=2[bg];"
        f"[fg_src]{fg_crop}[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,{post}[vout]"
    )
    return graph


def build_audio_filter(
    duration_sec: float | None = None,
    fade_sec: float = 0.25,
    *,
    fx_fade: bool = True,
    fx_speedramp: bool = False,
    speedramp_threshold_sec: float = 2.2,
    speedramp_factor: float = 3.0,
    kill_times_sec: list[float] | None = None,
) -> str:
    """Build audio filter with loudnorm, optional fades, and optional tempo hint."""
    parts = ["loudnorm=I=-16:TP=-1.5:LRA=11"]
    if fx_fade and fade_sec > 0:
        parts.append(f"afade=t=in:st=0:d={fade_sec:.2f}")
        if duration_sec is not None and duration_sec > fade_sec * 2:
            fade_out_start = max(0.0, duration_sec - fade_sec)
            parts.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")
    if fx_speedramp and kill_times_sec:
        windows = compute_speedramp_windows(
            kill_times_sec, threshold_sec=speedramp_threshold_sec
        )
        if windows:
            _ = max(1.5, min(4.0, float(speedramp_factor)))
    return ",".join(parts)


def build_encode_command(
    input_path: str | Path,
    output_path: str | Path,
    *,
    input_width: int = 1920,
    input_height: int = 1080,
    aspect_mode: str = "9:16",
    fps: int = 60,
    prefer_nvenc: bool = True,
    encoder: str | None = None,
    ffmpeg_path: str | None = None,
    start_sec: float | None = None,
    duration_sec: float | None = None,
    fade_sec: float = 0.25,
    overlay_text: str | None = None,
    fx_fade: bool = True,
    fx_color_grade: bool = False,
    fx_killfeed_crop: bool = False,
    fx_micro_zoom: bool = False,
    kill_times_sec: list[float] | None = None,
    fx_speedramp: bool = False,
    speedramp_threshold_sec: float = 2.2,
    speedramp_factor: float = 3.0,
    fx_music: bool = False,
    music_path: str | None = None,
    music_volume: float = 0.25,
    music_ducking: bool = True,
    has_audio: bool = True,
) -> list[str]:
    """Construct the full ffmpeg CLI command for encoding a single highlight clip."""
    exe = ffmpeg_path or find_ffmpeg() or "ffmpeg"
    enc = encoder or choose_video_encoder(prefer_nvenc=prefer_nvenc, ffmpeg_path=exe)

    use_music = bool(fx_music and music_path)

    cmd: list[str] = [exe, "-y"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend(["-i", str(input_path)])
    audio_input_idx = 0
    next_idx = 1
    if not has_audio:
        cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"])
        audio_input_idx = next_idx
        next_idx += 1
    music_input_idx = None
    if use_music:
        cmd.extend(["-stream_loop", "-1", "-i", str(music_path)])
        music_input_idx = next_idx
        next_idx += 1
    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", f"{duration_sec:.3f}"])

    v_filter = build_video_filter(
        input_width=input_width,
        input_height=input_height,
        aspect_mode=aspect_mode,
        fps=fps,
        duration_sec=duration_sec,
        fade_sec=fade_sec,
        overlay_text=overlay_text,
        fx_fade=fx_fade,
        fx_color_grade=fx_color_grade,
        fx_killfeed_crop=fx_killfeed_crop,
        fx_micro_zoom=fx_micro_zoom,
        kill_times_sec=kill_times_sec,
        fx_speedramp=fx_speedramp,
        speedramp_threshold_sec=speedramp_threshold_sec,
        speedramp_factor=speedramp_factor,
    )
    a_filter = build_audio_filter(
        duration_sec=duration_sec,
        fade_sec=fade_sec,
        fx_fade=fx_fade,
        fx_speedramp=fx_speedramp,
        speedramp_threshold_sec=speedramp_threshold_sec,
        speedramp_factor=speedramp_factor,
        kill_times_sec=kill_times_sec,
    )

    if use_music and music_input_idx is not None:
        vol = max(0.0, min(1.5, float(music_volume)))
        if music_ducking:
            audio_graph = (
                f"[{audio_input_idx}:a]{a_filter},asplit=2[game_main][game_sc];"
                f"[{music_input_idx}:a]volume={vol:.2f}[bgm_in];"
                f"[bgm_in][game_sc]sidechaincompress=threshold=0.05:ratio=6:attack=20:release=300[bgm_duck];"
                f"[game_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )
        else:
            audio_graph = (
                f"[{audio_input_idx}:a]{a_filter}[game_main];"
                f"[{music_input_idx}:a]volume={vol:.2f}[bgm_in];"
                f"[game_main][bgm_in]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            )

        if aspect_mode == "16:9":
            fc = f"[0:v]{v_filter}[vout];{audio_graph}"
        else:
            fc = f"{v_filter};{audio_graph}"
        cmd.extend(["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]"])
    else:
        if aspect_mode == "16:9":
            if has_audio:
                cmd.extend(["-vf", v_filter])
            else:
                cmd.extend(["-vf", v_filter, "-map", "0:v", "-map", f"{audio_input_idx}:a"])
        else:
            cmd.extend(["-filter_complex", v_filter, "-map", "[vout]", "-map", f"{audio_input_idx}:a?"])
        cmd.extend(["-af", a_filter])

    if enc == "h264_nvenc":
        cmd.extend([
            "-c:v", "h264_nvenc",
            "-preset", "p5",
            "-cq", "19",
            "-b:v", "0",
            "-pix_fmt", "yuv420p",
        ])
    else:
        cmd.extend([
            "-c:v", "libx264",
            "-preset", "fast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
        ])

    cmd.extend([
        "-c:a", "aac",
        "-b:a", "192k",
        "-ar", "48000",
        "-movflags", "+faststart",
        str(output_path),
    ])
    return cmd


def build_cover_command(
    input_path: str | Path,
    output_path: str | Path,
    *,
    timestamp_sec: float = 0.0,
    ffmpeg_path: str | None = None,
) -> list[str]:
    """Extract a single JPEG cover frame (e.g. 0.15s before the best kill)."""
    exe = ffmpeg_path or find_ffmpeg() or "ffmpeg"
    ts = max(0.0, float(timestamp_sec))
    return [
        exe,
        "-y",
        "-ss", f"{ts:.3f}",
        "-i", str(input_path),
        "-frames:v", "1",
        "-q:v", "2",
        str(output_path),
    ]


def build_concat_command(
    concat_list_path: str | Path,
    output_path: str | Path,
    *,
    ffmpeg_path: str | None = None,
) -> list[str]:
    """Concatenate encoded MP4 clips into a single montage.mp4 without re-encoding."""
    exe = ffmpeg_path or find_ffmpeg() or "ffmpeg"
    return [
        exe,
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_list_path),
        "-c", "copy",
        "-movflags", "+faststart",
        str(output_path),
    ]


def get_ffmpeg_status() -> dict[str, Any]:
    """Return ffmpeg availability, encoder status, and detected DirectShow audio device."""
    exe = find_ffmpeg()
    nvenc = probe_nvenc(exe) if exe else False
    audio_dev = detect_dshow_audio_device(exe) if exe else None
    return {
        "found": exe is not None,
        "path": exe or "",
        "nvenc_available": nvenc,
        "recommended_encoder": "h264_nvenc" if nvenc else "libx264",
        "audio_device": audio_dev or "",
    }
