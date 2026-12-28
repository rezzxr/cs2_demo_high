"""CS2 .cfg/.vdm generation and safe child-process recording controller."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Any


def generate_cs2_cfg(
    demo_name: str,
    clips: list[dict[str, Any]],
    player_name: str = "",
    steamid64: str = "",
) -> str:
    """Generate a CS2 console .cfg with keybinds to jump between highlight ticks."""
    lines = [
        "// CS2 Vertical Highlight Maker — Auto-generated CFG",
        f"// Demo: {demo_name}",
        f"// Player: {player_name or steamid64 or 'unknown'}",
        "// Использование: поместите файл в game/csgo/cfg/ и выполните: exec highlights.cfg",
        "",
        "sv_cheats 1",
        "cl_draw_only_deathnotices 1",
        "spec_show_xray 0",
        "demo_ui_enable 0",
        "",
        f'echo "=== Загружено клипов: {len(clips)} ==="',
    ]

    for idx, clip in enumerate(clips, start=1):
        start_tick = int(clip.get("start_tick", 0))
        end_tick = int(clip.get("end_tick", 0))
        label = clip.get("label", "CLIP")
        round_num = clip.get("round", "?")
        weapon = clip.get("primary_weapon", "")
        alias_name = f"hl_clip_{idx}"
        lines.append(
            f'alias "{alias_name}" "demo_gototick {start_tick}; echo [CLIP {idx}] '
            f'R{round_num} {label} {weapon} ({start_tick}->{end_tick})"'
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
    """Manages child processes (CS2 / ffmpeg) with safe stop & cleanup."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: list[subprocess.Popen[Any]] = []
        self._status: str = "idle"
        self._message: str = "Ожидание запуска."
        self._last_cfg: str = ""

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            alive = [p for p in self._processes if p.poll() is None]
            if self._status == "running" and not alive:
                self._status = "finished"
                self._message = "Все дочерние процессы завершены."
            return {
                "status": self._status,
                "message": self._message,
                "active_processes": len(alive),
                "last_cfg": self._last_cfg,
            }

    def start_recording(
        self,
        *,
        cfg_path: str | Path,
        commands: list[list[str]] | None = None,
    ) -> dict[str, Any]:
        """Start recording commands in the background (used on Windows with live CS2)."""
        with self._lock:
            if any(p.poll() is None for p in self._processes):
                return {
                    "status": "running",
                    "message": "Запись уже выполняется.",
                    "active_processes": len(self._processes),
                    "last_cfg": self._last_cfg,
                }
            self._processes = []
            self._last_cfg = str(cfg_path)
            started = 0
            errors: list[str] = []

            for cmd in commands or []:
                try:
                    proc = subprocess.Popen(cmd)
                    self._processes.append(proc)
                    started += 1
                except OSError as exc:
                    errors.append(str(exc))

            if started > 0:
                self._status = "running"
                self._message = f"Запущено процессов: {started}."
            else:
                self._status = "ready_cfg_only"
                detail = f" Ошибки: {'; '.join(errors)}" if errors else ""
                self._message = (
                    "Временный .cfg создан. Для живой автозаписи на Windows укажите путь к CS2 и ffmpeg."
                    + detail
                )

            return {
                "status": self._status,
                "message": self._message,
                "active_processes": started,
                "last_cfg": self._last_cfg,
            }

    def stop_all(self) -> dict[str, Any]:
        """Gracefully terminate all managed child processes."""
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
            self._status = "stopped"
            self._message = f"Остановлено процессов: {stopped}."
            return {
                "status": self._status,
                "message": self._message,
                "active_processes": 0,
                "last_cfg": self._last_cfg,
            }


recorder = RecordingController()
