"""FFmpeg discovery, NVENC/x264 selection, and 9:16 / 16:9 command builder."""

from __future__ import annotations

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


def build_video_filter(
    input_width: int = 1920,
    input_height: int = 1080,
    aspect_mode: str = "9:16",
    fps: int = 60,
    duration_sec: float | None = None,
    fade_sec: float = 0.25,
    overlay_text: str | None = None,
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

    fade_filters: list[str] = []
    if fade_sec > 0:
        fade_filters.append(f"fade=t=in:st=0:d={fade_sec:.2f}")
        if duration_sec is not None and duration_sec > fade_sec * 2:
            fade_out_start = max(0.0, duration_sec - fade_sec)
            fade_filters.append(f"fade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")

    text_filter = ""
    if overlay_text:
        safe = _escape_drawtext(overlay_text)
        text_filter = (
            f"drawtext=text='{safe}':fontcolor=white:fontsize=56:"
            f"x=(w-text_w)/2:y=96:box=1:boxcolor=black@0.45:boxborderw=18"
        )

    if aspect_mode == "16:9":
        chain = [base_norm, "scale=1920:1080:flags=lanczos", f"fps={int(fps)}"]
        chain.extend(fade_filters)
        if text_filter:
            chain.append(text_filter)
        return ",".join(chain)

    # Default: 9:16 (1080x1920) vertical layout
    # Blurred full-height background + crisp center crop around crosshair
    fg_crop = "crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale=1080:1920:flags=lanczos"
    if is_stretched_4_3:
        # For stretched 4:3 (e.g. 1280x960), take a square/vertical-friendly center crop
        # after normalizing to 16:9 so proportions match what the player saw on screen
        fg_crop = "crop=1080:1080:420:0,scale=1080:1080:flags=lanczos"

    post_parts = [f"fps={int(fps)}"]
    post_parts.extend(fade_filters)
    if text_filter:
        post_parts.append(text_filter)
    post = ",".join(post_parts)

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
) -> str:
    """Build audio filter with loudnorm and smooth fade-in/out."""
    parts = ["loudnorm=I=-16:TP=-1.5:LRA=11"]
    if fade_sec > 0:
        parts.append(f"afade=t=in:st=0:d={fade_sec:.2f}")
        if duration_sec is not None and duration_sec > fade_sec * 2:
            fade_out_start = max(0.0, duration_sec - fade_sec)
            parts.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")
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
) -> list[str]:
    """Construct the full ffmpeg CLI command for encoding a single highlight clip."""
    exe = ffmpeg_path or find_ffmpeg() or "ffmpeg"
    enc = encoder or choose_video_encoder(prefer_nvenc=prefer_nvenc, ffmpeg_path=exe)

    cmd: list[str] = [exe, "-y"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.3f}"])
    cmd.extend(["-i", str(input_path)])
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
    )
    a_filter = build_audio_filter(duration_sec=duration_sec, fade_sec=fade_sec)

    if aspect_mode == "16:9":
        cmd.extend(["-vf", v_filter])
    else:
        cmd.extend(["-filter_complex", v_filter, "-map", "[vout]", "-map", "0:a?"])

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


def get_ffmpeg_status() -> dict[str, Any]:
    """Return ffmpeg availability and encoder status for the UI."""
    exe = find_ffmpeg()
    nvenc = probe_nvenc(exe) if exe else False
    return {
        "found": exe is not None,
        "path": exe or "",
        "nvenc_available": nvenc,
        "recommended_encoder": "h264_nvenc" if nvenc else "libx264",
    }
