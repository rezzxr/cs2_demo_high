"""Tests for ffmpeg 9:16 / 16:9 command builder, 1280x960 4:3 handling, NVENC fallback, and audio."""

from app.ffmpeg_builder import build_audio_filter, build_encode_command, build_video_filter


def test_9_16_vertical_1920x1080_filter():
    vf = build_video_filter(1920, 1080, aspect_mode="9:16", fps=60, duration_sec=10.0)
    assert "1080:1920" in vf
    assert "boxblur" in vf
    assert "fps=60" in vf
    assert "fade=t=in:st=0:d=0.25" in vf
    assert "fade=t=out:st=9.75:d=0.25" in vf
    assert "drawtext" not in vf


def test_9_16_stretched_4_3_1280x960_normalization():
    vf = build_video_filter(1280, 960, aspect_mode="9:16", fps=60, duration_sec=8.0)
    # Must normalize stretched 4:3 to 16:9 square-pixel space before cropping
    assert "scale=1920:1080:flags=lanczos,setsar=1" in vf
    assert "boxblur" in vf
    assert "crop=1080:1080" in vf


def test_16_9_horizontal_mode_with_optional_overlay():
    vf = build_video_filter(
        1280, 960, aspect_mode="16:9", fps=60, duration_sec=12.0, overlay_text="ACE • de_mirage"
    )
    assert "scale=1920:1080" in vf
    assert "boxblur" not in vf
    assert "drawtext=" in vf
    assert "ACE" in vf


def test_audio_filter_loudnorm_and_fades():
    af = build_audio_filter(duration_sec=10.0, fade_sec=0.25)
    assert "loudnorm=" in af
    assert "afade=t=in:st=0:d=0.25" in af
    assert "afade=t=out:st=9.75:d=0.25" in af


def test_build_encode_command_nvenc_and_x264_fallback():
    cmd_x264 = build_encode_command(
        "in.mkv", "out.mp4", aspect_mode="9:16", encoder="libx264", ffmpeg_path="ffmpeg"
    )
    assert "libx264" in cmd_x264
    assert "-filter_complex" in cmd_x264
    assert "loudnorm=" in " ".join(cmd_x264)

    cmd_nvenc = build_encode_command(
        "in.mkv", "out.mp4", aspect_mode="16:9", encoder="h264_nvenc", ffmpeg_path="ffmpeg"
    )
    assert "h264_nvenc" in cmd_nvenc
    assert "-vf" in cmd_nvenc
