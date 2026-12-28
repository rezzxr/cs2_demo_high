"""Tests for ffmpeg 9:16 / 16:9 command builder, 1280x960 4:3 handling, NVENC fallback, and audio."""

from app.ffmpeg_builder import (
    build_audio_filter,
    build_capture_command,
    build_concat_command,
    build_cover_command,
    build_encode_command,
    build_video_filter,
    compute_speedramp_windows,
    parse_dshow_audio_devices,
)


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


def test_clean_mode_all_fx_off():
    cmd = build_encode_command(
        "in.mkv",
        "out.mp4",
        aspect_mode="9:16",
        encoder="libx264",
        ffmpeg_path="ffmpeg",
        fx_fade=False,
        fx_color_grade=False,
        fx_killfeed_crop=False,
        fx_micro_zoom=False,
        fx_speedramp=False,
        fx_music=False,
        overlay_text=None,
    )
    joined = " ".join(cmd)
    assert "fade=" not in joined
    assert "afade=" not in joined
    assert "eq=" not in joined
    assert "setpts=" not in joined
    assert "sidechaincompress" not in joined
    assert "drawtext=" not in joined
    assert "kf_src" not in joined


def test_speedramp_option_only():
    windows = compute_speedramp_windows([1.0, 5.0], threshold_sec=2.2, return_before_sec=0.7)
    assert len(windows) == 1
    assert windows[0][1] == 4.3
    vf = build_video_filter(
        1920,
        1080,
        aspect_mode="9:16",
        fx_fade=False,
        fx_speedramp=True,
        kill_times_sec=[1.0, 5.0],
        speedramp_threshold_sec=2.2,
        speedramp_factor=3.0,
    )
    assert "setpts=" in vf
    assert "PTS/3.00" in vf


def test_micro_zoom_option_only():
    vf = build_video_filter(
        1920,
        1080,
        aspect_mode="9:16",
        fx_fade=False,
        fx_micro_zoom=True,
        kill_times_sec=[2.0, 4.5],
    )
    assert "eq=contrast=1.08" in vf
    assert "iw/1.06" in vf
    assert "between(t,2.000,2.180)" in vf


def test_killfeed_9_16_option_only():
    vf = build_video_filter(
        1920,
        1080,
        aspect_mode="9:16",
        fx_fade=False,
        fx_killfeed_crop=True,
    )
    assert "split=3" in vf
    assert "[kf_src]" in vf
    assert "overlay=(W-w)/2:190" in vf


def test_music_with_sidechaincompress():
    cmd = build_encode_command(
        "in.mkv",
        "out.mp4",
        aspect_mode="9:16",
        encoder="libx264",
        ffmpeg_path="ffmpeg",
        fx_fade=False,
        fx_music=True,
        music_path="music.mp3",
        music_volume=0.3,
        music_ducking=True,
    )
    joined = " ".join(cmd)
    assert "music.mp3" in joined
    assert "volume=0.30" in joined
    assert "sidechaincompress" in joined
    assert "amix=inputs=2" in joined


def test_capture_cover_and_concat_commands():
    cap = build_capture_command("raw_capture_01.mkv", duration_sec=10.0, audio_device="Stereo Mix", ffmpeg_path="ffmpeg")
    assert "gdigrab" in cap
    assert "audio=Stereo Mix" in cap

    cap_no_audio = build_capture_command("raw_capture_01.mkv", duration_sec=10.0, audio_device=None, ffmpeg_path="ffmpeg")
    assert "gdigrab" in cap_no_audio
    assert "dshow" not in cap_no_audio

    cov = build_cover_command("out.mp4", "cover_01.jpg", timestamp_sec=3.2, ffmpeg_path="ffmpeg")
    assert "-frames:v" in cov and "cover_01.jpg" in cov

    cat = build_concat_command("concat_list.txt", "montage.mp4", ffmpeg_path="ffmpeg")
    assert "concat" in cat and "montage.mp4" in cat


def test_capture_command_uses_hwnd():
    cmd = build_capture_command("raw.mkv", hwnd=123456, fps=60, ffmpeg_path="ffmpeg")
    assert "hwnd=123456" in cmd
    assert "desktop" not in cmd


def test_parse_dshow_excludes_microphones_and_picks_loopback():
    sample_output = '''
[dshow @ 000] DirectShow audio devices
[dshow @ 000]  "Microphone (Realtek Audio)" (audio)
[dshow @ 000]  "Микрофон (HyperX)" (audio)
[dshow @ 000]  "Headset Mic" (audio)
[dshow @ 000]  "Stereo Mix (Realtek Audio)" (audio)
'''
    assert parse_dshow_audio_devices(sample_output) == "Stereo Mix (Realtek Audio)"

    only_mics = '''
[dshow @ 000] DirectShow audio devices
[dshow @ 000]  "Microphone (USB)" (audio)
[dshow @ 000]  "Webcam Audio" (audio)
'''
    assert parse_dshow_audio_devices(only_mics) is None


def test_encode_command_injects_anullsrc_when_no_audio():
    cmd = build_encode_command(
        "raw.mkv",
        "out.mp4",
        aspect_mode="9:16",
        encoder="libx264",
        ffmpeg_path="ffmpeg",
        has_audio=False,
    )
    joined = " ".join(cmd)
    assert "anullsrc=channel_layout=stereo:sample_rate=48000" in joined
