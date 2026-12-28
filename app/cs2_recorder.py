"""CS2 path discovery, .cfg/.vdm generation, and real background capture/encode controller."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

from app.config import DEFAULT_CS2_CFG_DIR, DEFAULT_CS2_CSGO_DIR, DEFAULT_CS2_EXE
from app.ffmpeg_builder import (
    build_capture_command,
    build_concat_command,
    build_cover_command,
    build_encode_command,
    choose_video_encoder,
    detect_dshow_audio_device,
    find_ffmpeg,
)


def build_steam_launch_uri(
    width: int = 1920,
    height: int = 1080,
    cfg_name: str = "clipper_auto.cfg",
) -> str:
    """Build a steam://rungameid/730//... URI with -condebug and URL-encoded args."""
    args = f"-windowed -noborder -condebug -w {int(width)} -h {int(height)} +exec {cfg_name}"
    encoded = urllib.parse.quote(args, safe="-+")
    return f"steam://rungameid/730//{encoded}"


def make_run_output_dir(base_dir: str | Path, demo_name: str) -> Path:
    """Create a timestamped output subfolder: <base_dir>/<demo_stem>_<YYYYMMDD_HHMMSS>."""
    stem = Path(demo_name or "demo").stem
    safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", stem).strip("_") or "demo"
    stamp = time.strftime("%Y%m%d_%H%M%S")
    run_dir = Path(base_dir) / f"{safe_stem}_{stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def parse_console_markers(text: str) -> list[str]:
    """Extract all [CLIPPER_*] markers present in a CS2 console.log chunk."""
    return re.findall(r"\[CLIPPER_[A-Z0-9_]+\]", text or "")


def wait_for_console_marker(
    log_path: str | Path,
    marker: str,
    start_offset: int = 0,
    stop_event: threading.Event | None = None,
    timeout_sec: float = 90.0,
    poll_interval: float = 0.25,
) -> tuple[bool, int]:
    """Tail console.log from start_offset until marker is seen or timeout/stop_event."""
    path = Path(log_path)
    offset = max(0, int(start_offset))
    deadline = time.monotonic() + max(0.5, float(timeout_sec))
    while time.monotonic() < deadline:
        if stop_event is not None and stop_event.is_set():
            return False, offset
        if path.exists():
            try:
                size = path.stat().st_size
                if size < offset:
                    offset = 0
                if size > offset:
                    with path.open("r", encoding="utf-8", errors="ignore") as fh:
                        fh.seek(offset)
                        chunk = fh.read()
                        offset = fh.tell()
                    if marker in parse_console_markers(chunk):
                        return True, offset
            except OSError:
                pass
        time.sleep(poll_interval)
    return False, offset


def find_cs2_hwnd() -> int | None:
    """Find the main visible window HWND of cs2.exe via Win32 ctypes API.

    Never minimizes CS2 or sets TOPMOST so the engine continues rendering behind other windows.
    """
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        # Look up cs2.exe PID via tasklist
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        pids: set[int] = set()
        for line in (proc.stdout or "").splitlines():
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) >= 2 and parts[0].lower() == "cs2.exe":
                try:
                    pids.add(int(parts[1]))
                except ValueError:
                    continue
        if not pids:
            return None

        user32 = ctypes.windll.user32
        found_hwnds: list[int] = []

        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in pids:
                return True
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w > 100 and h > 100:
                    found_hwnds.append(int(hwnd))
            return True

        user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        return found_hwnds[0] if found_hwnds else None
    except Exception:
        return None


def find_steam_exe() -> str | None:
    """Locate steam.exe via Windows registry (SteamExe or SteamPath)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            for value_name, suffix in (("SteamExe", ""), ("SteamPath", "steam.exe")):
                try:
                    raw, _ = winreg.QueryValueEx(key, value_name)
                    candidate = Path(raw) / suffix if suffix else Path(raw)
                    if candidate.exists():
                        return str(candidate)
                except OSError:
                    continue
    except Exception:
        pass
    return None


def launch_cs2_via_steam(
    width: int = 1920,
    height: int = 1080,
    cfg_name: str = "clipper_auto.cfg",
) -> tuple[bool, str]:
    """Launch CS2 through Steam protocol URI (or steam.exe -applaunch 730 fallback)."""
    uri = build_steam_launch_uri(width=width, height=height, cfg_name=cfg_name)
    if hasattr(os, "startfile"):
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            return True, uri
        except OSError:
            pass

    steam_exe = find_steam_exe()
    if steam_exe:
        try:
            subprocess.Popen([
                steam_exe,
                "-applaunch", "730",
                "-windowed",
                "-noborder",
                "-w", str(int(width)),
                "-h", str(int(height)),
                "+exec", cfg_name,
            ])
            return True, f"{steam_exe} -applaunch 730"
        except OSError as exc:
            return False, str(exc)
    return False, f"Не удалось открыть {uri} и не найден steam.exe"


def is_cs2_running() -> bool:
    """Check if cs2.exe is currently present in the Windows process list."""
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq cs2.exe", "/NH"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return "cs2.exe" in (proc.stdout or "").lower()
    except (OSError, subprocess.SubprocessError):
        return False


def wait_for_cs2_process(
    stop_event: threading.Event,
    timeout_sec: float = 60.0,
    poll_interval: float = 1.5,
) -> bool:
    """Poll until cs2.exe appears in tasklist or timeout/stop_event occurs."""
    deadline = time.monotonic() + max(1.0, float(timeout_sec))
    while time.monotonic() < deadline and not stop_event.is_set():
        if is_cs2_running():
            return True
        time.sleep(poll_interval)
    return False


def kill_cs2_process() -> None:
    """Force-terminate cs2.exe on Windows via taskkill."""
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            ["taskkill", "/IM", "cs2.exe", "/F"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _parse_libraryfolders_vdf(vdf_path: Path) -> list[Path]:
    """Extract Steam library paths from steamapps/libraryfolders.vdf."""
    if not vdf_path.exists():
        return []
    try:
        text = vdf_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    paths: list[Path] = []
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        raw = match.group(1).replace("\\\\", "\\")
        paths.append(Path(raw))
    return paths


def find_cs2_paths() -> dict[str, str]:
    """Auto-discover CS2 paths via Windows Steam registry + libraryfolders.vdf."""
    candidates: list[Path] = [Path(DEFAULT_CS2_EXE)]

    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                steam_path_str, _ = winreg.QueryValueEx(key, "SteamPath")
                steam_root = Path(steam_path_str)
                libs = [steam_root] + _parse_libraryfolders_vdf(
                    steam_root / "steamapps" / "libraryfolders.vdf"
                )
                for lib in libs:
                    candidates.insert(
                        0,
                        lib / "steamapps" / "common" / "Counter-Strike Global Offensive" / "game" / "bin" / "win64" / "cs2.exe",
                    )
        except Exception:
            pass

    for exe in candidates:
        if exe.exists():
            # .../game/bin/win64/cs2.exe -> .../game/csgo
            game_dir = exe.parent.parent.parent
            csgo_dir = game_dir / "csgo"
            cfg_dir = csgo_dir / "cfg"
            return {
                "found": "true",
                "cs2_path": str(exe),
                "cs2_csgo_dir": str(csgo_dir),
                "cs2_cfg_dir": str(cfg_dir),
            }

    return {
        "found": "false",
        "cs2_path": DEFAULT_CS2_EXE,
        "cs2_csgo_dir": DEFAULT_CS2_CSGO_DIR,
        "cs2_cfg_dir": DEFAULT_CS2_CFG_DIR,
    }


def generate_cs2_cfg(
    demo_name: str,
    clips: list[dict[str, Any]],
    player_name: str = "",
    steamid64: str = "",
    *,
    hide_hud: bool = False,
    auto_playdemo: bool = False,
    quit_after: bool = False,
) -> str:
    """Generate a CS2 console .cfg with keybinds/jumps for highlight ticks."""
    lines = [
        "// CS2 Highlight Studio — Auto-generated CFG",
        f"// Demo: {demo_name}",
        f"// Player: {player_name or steamid64 or 'unknown'}",
        "",
        "sv_cheats 1",
        "spec_show_xray 0",
        "demo_ui_enable 0",
    ]
    if hide_hud:
        lines.append("cl_draw_only_deathnotices 1")

    lines.append(f'echo "=== Загружено клипов: {len(clips)} ==="')
    lines.append('echo "[CLIPPER_READY]"')

    if auto_playdemo and demo_name:
        demo_stem = Path(demo_name).name
        lines.append(f'playdemo "{demo_stem}"')
        if player_name:
            lines.append(f'spec_player "{player_name}"')

    for idx, clip in enumerate(clips, start=1):
        start_tick = int(clip.get("start_tick", 0))
        end_tick = int(clip.get("end_tick", 0))
        label = clip.get("label", "CLIP")
        round_num = clip.get("round", "?")
        weapon = clip.get("primary_weapon", "")
        alias_name = f"hl_clip_{idx}"
        tag = f"{idx:02d}"
        lines.append(
            f'alias "{alias_name}" "echo [CLIPPER_START_{tag}]; demo_gototick {start_tick}; '
            f'echo [CLIP {idx}] R{round_num} {label} {weapon} ({start_tick}->{end_tick}); '
            f'echo [CLIPPER_END_{tag}]"'
        )
        if idx <= 9:
            lines.append(f'bind "F{idx}" "{alias_name}"')

    if clips:
        first_tick = int(clips[0].get("start_tick", 0))
        lines.extend([
            "",
            "// Клавиши F1..F9 — быстрый переход к клипам 1..9",
            f"demo_gototick {first_tick}",
        ])

    if quit_after:
        lines.append("echo \"=== Автозапись завершена ===\"")
    return "\n".join(lines) + "\n"


def generate_vdm(demo_path: str, clips: list[dict[str, Any]]) -> str:
    """Generate a Source/CS2 .vdm timeline file for highlight jump actions."""
    lines = ["demoactions", "{"]
    action_idx = 1

    for idx, clip in enumerate(clips, start=1):
        start_tick = int(clip.get("start_tick", 0))
        end_tick = int(clip.get("end_tick", start_tick + 384))
        label = clip.get("label", "CLIP")
        round_num = clip.get("round", "?")

        lines.extend([
            f'\t"{action_idx}"',
            "\t{",
            '\t\tfactory "PlayCommands"',
            f'\t\tname "clip_{idx}_start_R{round_num}_{label}"',
            f'\t\tstarttick "{start_tick}"',
            f'\t\tcommands "demo_pause 0; echo START CLIP {idx}: R{round_num} {label}"',
            "\t}",
        ])
        action_idx += 1

        next_start = int(clips[idx].get("start_tick", 0)) if idx < len(clips) else None
        stop_cmd = (
            f"demo_gototick {next_start}"
            if next_start is not None
            else "demo_pause 1; echo ALL CLIPS FINISHED"
        )
        lines.extend([
            f'\t"{action_idx}"',
            "\t{",
            '\t\tfactory "PlayCommands"',
            f'\t\tname "clip_{idx}_end_R{round_num}_{label}"',
            f'\t\tstarttick "{end_tick}"',
            f'\t\tcommands "{stop_cmd}"',
            "\t}",
        ])
        action_idx += 1

    lines.append("}")
    return "\n".join(lines) + "\n"


def write_export_file(content: str, output_path: str | Path) -> Path:
    """Write generated .cfg or .vdm text safely as UTF-8."""
    dest = Path(output_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    return dest


class RecordingController:
    """Manages real CS2 + ffmpeg capture/encode lifecycle with live status and safe stop."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._processes: list[subprocess.Popen[Any]] = []
        self._temp_files: list[Path] = []
        self._state: dict[str, Any] = {
            "status": "idle",
            "stage": "idle",
            "message": "Ожидание запуска.",
            "clip_index": 0,
            "clip_total": 0,
            "active_processes": 0,
            "audio_warning": "",
            "last_cfg": "",
            "output_dir": "",
            "file_size_mb": 0.0,
        }

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            alive = [p for p in self._processes if p.poll() is None]
            snapshot = dict(self._state)
            snapshot["active_processes"] = len(alive)
            return snapshot

    def _update(self, **kwargs: Any) -> None:
        with self._lock:
            self._state.update(kwargs)

    def _cleanup_temp_files(self) -> None:
        with self._lock:
            files = list(self._temp_files)
            self._temp_files.clear()
        for f in files:
            try:
                if f.exists():
                    f.unlink(missing_ok=True)
            except OSError:
                pass

    def _run_pipeline(
        self,
        *,
        demo_path: str,
        clips: list[dict[str, Any]],
        output_dir: Path,
        cs2_path: str,
        cs2_csgo_dir: str,
        cs2_cfg_dir: str,
        player_name: str,
        steamid64: str,
        options: dict[str, Any],
    ) -> None:
        ffmpeg_exe = find_ffmpeg()
        if not ffmpeg_exe:
            self._update(
                status="error",
                stage="no_ffmpeg",
                message="ffmpeg не найден в PATH и bin/ffmpeg.exe. Сборка MP4 невозможна.",
            )
            return

        output_dir.mkdir(parents=True, exist_ok=True)
        cfg_dir = Path(cs2_cfg_dir) if cs2_cfg_dir else Path(DEFAULT_CS2_CFG_DIR)
        csgo_dir = Path(cs2_csgo_dir) if cs2_csgo_dir else Path(DEFAULT_CS2_CSGO_DIR)
        cfg_path = cfg_dir / "clipper_auto.cfg"
        temp_demo_name = "clipper_temp.dem"
        temp_demo_path = csgo_dir / temp_demo_name

        # Copy demo to csgo/ folder for reliable playdemo
        try:
            csgo_dir.mkdir(parents=True, exist_ok=True)
            cfg_dir.mkdir(parents=True, exist_ok=True)
            if Path(demo_path).exists():
                shutil.copy2(demo_path, temp_demo_path)
                with self._lock:
                    self._temp_files.append(temp_demo_path)
        except OSError as exc:
            self._update(
                status="error",
                stage="copy_demo_error",
                message=f"Не удалось скопировать .dem в папку csgo: {exc}",
            )
            return

        # Write clipper_auto.cfg
        cfg_content = generate_cs2_cfg(
            demo_name=temp_demo_name,
            clips=clips,
            player_name=player_name,
            steamid64=steamid64,
            hide_hud=bool(options.get("fx_hide_hud", False)),
            auto_playdemo=True,
            quit_after=True,
        )
        try:
            write_export_file(cfg_content, cfg_path)
            with self._lock:
                self._temp_files.append(cfg_path)
            self._update(last_cfg=str(cfg_path))
        except OSError as exc:
            self._update(
                status="error",
                stage="write_cfg_error",
                message=f"Не удалось записать clipper_auto.cfg: {exc}",
            )
            self._cleanup_temp_files()
            return

        # Detect DirectShow audio device
        audio_dev = options.get("audio_device") or detect_dshow_audio_device(ffmpeg_exe)
        audio_warning = ""
        if not audio_dev:
            audio_warning = "Аудиовход DirectShow не найден — запись будет только видео."
        self._update(audio_warning=audio_warning)

        input_w = int(options.get("input_width", 1920))
        input_h = int(options.get("input_height", 1080))
        fps = int(options.get("fps", 60))

        # Launch CS2 via Steam protocol (avoids Windows permission error on direct cs2.exe Popen)
        self._update(stage="launch_cs2", message="Ожидание запуска CS2 через Steam…")
        launched, launch_info = launch_cs2_via_steam(
            width=input_w, height=input_h, cfg_name="clipper_auto.cfg"
        )
        if launched:
            if not wait_for_cs2_process(self._stop_event, timeout_sec=60.0):
                self._update(
                    message="CS2 не появилась за 60 с — продолжаю ожидание/проверку…"
                )
        else:
            self._update(message=f"Запуск через Steam не удался: {launch_info}")

        prefer_nvenc = bool(options.get("use_nvenc", True))
        encoder = choose_video_encoder(prefer_nvenc=prefer_nvenc, ffmpeg_path=ffmpeg_exe)
        encoded_files: list[Path] = []
        keep_raw = bool(options.get("keep_raw_mkv", False))

        for idx, clip in enumerate(clips, start=1):
            if self._stop_event.is_set():
                break

            duration_sec = max(2.0, float(clip.get("duration_sec", 8.0) or 8.0))
            raw_mkv = output_dir / f"raw_capture_{idx:02d}.mkv"
            map_name = clip.get("map_name", "map")
            label = clip.get("label", "CLIP")
            out_mp4 = output_dir / f"{idx:02d}_{map_name}_{label}.mp4"

            self._update(
                stage="capture",
                clip_index=idx,
                clip_total=len(clips),
                message=f"Запись клипа {idx}/{len(clips)} ({map_name} {label})…",
            )

            cap_cmd = build_capture_command(
                raw_mkv,
                duration_sec=duration_sec,
                input_width=input_w,
                input_height=input_h,
                fps=fps,
                audio_device=audio_dev or None,
                ffmpeg_path=ffmpeg_exe,
            )
            try:
                proc = subprocess.Popen(cap_cmd)
                with self._lock:
                    self._processes.append(proc)
                proc.wait()
            except OSError as exc:
                self._update(message=f"Ошибка захвата клипа {idx}: {exc}")
                continue

            if self._stop_event.is_set():
                break

            self._update(
                stage="encode",
                message=f"Кодирование клипа {idx}/{len(clips)} ({encoder})…",
            )

            start_tick = int(clip.get("start_tick", 0))
            tick_rate = 64.0
            kill_times_sec = [
                max(0.0, (int(t) - start_tick) / tick_rate)
                for t in clip.get("kill_ticks", [])
            ]
            overlay = (
                f"{label}  •  {map_name}" if options.get("show_overlay_badge") else None
            )

            enc_cmd = build_encode_command(
                raw_mkv,
                out_mp4,
                input_width=input_w,
                input_height=input_h,
                aspect_mode=str(options.get("aspect_mode", "9:16")),
                fps=fps,
                encoder=encoder,
                ffmpeg_path=ffmpeg_exe,
                duration_sec=duration_sec,
                overlay_text=overlay,
                fx_fade=bool(options.get("fx_fade", False)),
                fx_color_grade=bool(options.get("fx_color_grade", False)),
                fx_killfeed_crop=bool(options.get("fx_killfeed_crop", False)),
                fx_micro_zoom=bool(options.get("fx_micro_zoom", False)),
                kill_times_sec=kill_times_sec,
                fx_speedramp=bool(options.get("fx_speedramp", False)),
                speedramp_threshold_sec=float(options.get("speedramp_threshold_sec", 2.2)),
                speedramp_factor=float(options.get("speedramp_factor", 3.0)),
                fx_music=bool(options.get("fx_music", False)),
                music_path=str(options.get("music_path", "") or ""),
                music_volume=float(options.get("music_volume", 0.25)),
                music_ducking=bool(options.get("music_ducking", True)),
            )

            rc = self._run_blocking(enc_cmd)
            if rc != 0 and encoder == "h264_nvenc" and not self._stop_event.is_set():
                # Automatic fallback to libx264 on NVENC codec error
                self._update(message=f"NVENC недоступен для клипа {idx}, откат на libx264…")
                enc_cmd_fb = build_encode_command(
                    raw_mkv,
                    out_mp4,
                    input_width=input_w,
                    input_height=input_h,
                    aspect_mode=str(options.get("aspect_mode", "9:16")),
                    fps=fps,
                    encoder="libx264",
                    ffmpeg_path=ffmpeg_exe,
                    duration_sec=duration_sec,
                    overlay_text=overlay,
                    fx_fade=bool(options.get("fx_fade", False)),
                    fx_color_grade=bool(options.get("fx_color_grade", False)),
                    fx_killfeed_crop=bool(options.get("fx_killfeed_crop", False)),
                    fx_micro_zoom=bool(options.get("fx_micro_zoom", False)),
                    kill_times_sec=kill_times_sec,
                    fx_speedramp=bool(options.get("fx_speedramp", False)),
                    speedramp_threshold_sec=float(options.get("speedramp_threshold_sec", 2.2)),
                    speedramp_factor=float(options.get("speedramp_factor", 3.0)),
                    fx_music=bool(options.get("fx_music", False)),
                    music_path=str(options.get("music_path", "") or ""),
                    music_volume=float(options.get("music_volume", 0.25)),
                    music_ducking=bool(options.get("music_ducking", True)),
                )
                rc = self._run_blocking(enc_cmd_fb)

            if rc == 0 and out_mp4.exists():
                encoded_files.append(out_mp4)
                size_mb = round(out_mp4.stat().st_size / (1024 * 1024), 2)
                self._update(file_size_mb=size_mb)

                if options.get("fx_generate_cover"):
                    best_tick = int(clip.get("best_kill_tick", start_tick))
                    cover_ts = max(0.0, (best_tick - start_tick) / tick_rate - 0.15)
                    cover_path = output_dir / f"cover_{idx:02d}.jpg"
                    self._run_blocking(
                        build_cover_command(
                            out_mp4, cover_path, timestamp_sec=cover_ts, ffmpeg_path=ffmpeg_exe
                        )
                    )

            if not keep_raw and raw_mkv.exists():
                raw_mkv.unlink(missing_ok=True)

        # Optional concat into montage.mp4
        if (
            not self._stop_event.is_set()
            and options.get("fx_concat_montage")
            and len(encoded_files) >= 2
        ):
            self._update(stage="concat", message="Склейка общего montage.mp4…")
            list_file = output_dir / "concat_list.txt"
            list_file.write_text(
                "\n".join(f"file '{p.name}'" for p in encoded_files),
                encoding="utf-8",
            )
            self._run_blocking(
                build_concat_command(list_file, output_dir / "montage.mp4", ffmpeg_path=ffmpeg_exe)
            )
            list_file.unlink(missing_ok=True)

        kill_cs2_process()
        self._cleanup_temp_files()
        if self._stop_event.is_set():
            self._update(status="stopped", stage="stopped", message="Запись остановлена пользователем.")
        else:
            self._update(
                status="finished",
                stage="done",
                message=f"Готово! Собрано клипов: {len(encoded_files)}/{len(clips)}.",
            )

    def _run_blocking(self, cmd: list[str]) -> int:
        try:
            proc = subprocess.Popen(cmd)
            with self._lock:
                self._processes.append(proc)
            return proc.wait()
        except OSError:
            return 1

    def start_recording(
        self,
        *,
        demo_path: str = "",
        clips: list[dict[str, Any]] | None = None,
        output_dir: str | Path = "",
        cs2_path: str = "",
        cs2_csgo_dir: str = "",
        cs2_cfg_dir: str = "",
        player_name: str = "",
        steamid64: str = "",
        options: dict[str, Any] | None = None,
        cfg_path: str | Path = "",
        commands: list[list[str]] | None = None,
    ) -> dict[str, Any]:
        """Start the real background CS2 + ffmpeg recording/encoding pipeline."""
        with self._lock:
            if self._thread and self._thread.is_alive():
                return dict(self._state)

            self._stop_event.clear()
            self._processes = []
            self._temp_files = []
            out_dir = Path(output_dir) if output_dir else Path("output")
            self._state.update({
                "status": "running",
                "stage": "starting",
                "message": "Подготовка к записи и сборке MP4…",
                "clip_index": 0,
                "clip_total": len(clips or []),
                "output_dir": str(out_dir),
                "last_cfg": str(cfg_path),
                "audio_warning": "",
                "file_size_mb": 0.0,
            })

            self._thread = threading.Thread(
                target=self._run_pipeline,
                kwargs={
                    "demo_path": demo_path,
                    "clips": clips or [],
                    "output_dir": out_dir,
                    "cs2_path": cs2_path,
                    "cs2_csgo_dir": cs2_csgo_dir,
                    "cs2_cfg_dir": cs2_cfg_dir,
                    "player_name": player_name,
                    "steamid64": steamid64,
                    "options": options or {},
                },
                daemon=True,
            )
            self._thread.start()
            return dict(self._state)

    def stop_all(self) -> dict[str, Any]:
        """Gracefully terminate ffmpeg and cs2.exe and remove temp .cfg and .dem copy."""
        self._stop_event.set()
        with self._lock:
            stopped = 0
            for proc in self._processes:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=3)
                    except (subprocess.TimeoutExpired, OSError):
                        try:
                            proc.kill()
                        except OSError:
                            pass
                    stopped += 1
            self._processes = []

        kill_cs2_process()
        self._cleanup_temp_files()
        self._update(
            status="stopped",
            stage="stopped",
            active_processes=0,
            message=f"Остановлено процессов: {stopped}. Временные файлы удалены.",
        )
        return self.get_status()


recorder = RecordingController()
