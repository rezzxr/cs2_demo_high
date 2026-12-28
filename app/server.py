"""FastAPI local backend for CS2 Highlight Studio."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    DEFAULT_CS2_CFG_DIR,
    DEFAULT_CS2_CSGO_DIR,
    DEFAULT_CS2_EXE,
    DEMOS_DIR,
    OUTPUT_DIR,
    ensure_dirs,
    load_settings,
    save_settings,
)
from app.cs2_recorder import (
    find_cs2_paths,
    generate_cs2_cfg,
    generate_vdm,
    recorder,
    write_export_file,
)
from app.demo_scanner import DemoScanError, parse_demo_file, scan_folder
from app.ffmpeg_builder import build_encode_command, get_ffmpeg_status
from app.highlight_detector import detect_highlights, filter_by_threshold

STATIC_DIR = Path(__file__).resolve().parent / "static"

# In-memory store of parsed demos for the current session
_DEMO_STORE: dict[str, dict[str, Any]] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    yield
    recorder.stop_all()


app = FastAPI(title="CS2 Highlight Studio", version="2.0.0", lifespan=lifespan)


class FolderScanRequest(BaseModel):
    folder_path: str


class BatchQueueRequest(BaseModel):
    folder_path: str
    steamid64: str
    min_threshold: str = "2K+"
    kill_window_sec: float = Field(default=12.0, ge=1.0, le=60.0)


class DemoPathRequest(BaseModel):
    demo_path: str


class HighlightsRequest(BaseModel):
    demo_id: str
    steamid64: str
    player_name: str = ""
    kill_window_sec: float = Field(default=12.0, ge=1.0, le=60.0)
    pre_pad_sec: float = Field(default=3.5, ge=0.0, le=15.0)
    post_pad_sec: float = Field(default=2.5, ge=0.0, le=15.0)
    opening_window_sec: float = Field(default=20.0, ge=5.0, le=60.0)
    weapon_filter: str = "all"


class ExportRequest(BaseModel):
    demo_id: str
    steamid64: str = ""
    player_name: str = ""
    clips: list[dict[str, Any]]
    aspect_mode: str = "9:16"
    input_width: int = 1920
    input_height: int = 1080
    fps: int = 60
    use_nvenc: bool = True
    show_overlay_badge: bool = False
    output_dir: str = ""
    cs2_path: str = DEFAULT_CS2_EXE
    cs2_csgo_dir: str = DEFAULT_CS2_CSGO_DIR
    cs2_cfg_dir: str = DEFAULT_CS2_CFG_DIR
    # Independent optional FX toggles (all off by default)
    fx_hide_hud: bool = False
    fx_speedramp: bool = False
    speedramp_threshold_sec: float = 2.2
    speedramp_factor: float = 3.0
    fx_micro_zoom: bool = False
    fx_music: bool = False
    music_path: str = ""
    music_volume: float = 0.25
    music_ducking: bool = True
    fx_killfeed_crop: bool = False
    fx_color_grade: bool = False
    fx_fade: bool = False
    fx_concat_montage: bool = False
    fx_generate_cover: bool = False
    keep_raw_mkv: bool = False


class SettingsUpdateRequest(BaseModel):
    updates: dict[str, Any]


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    return load_settings()


@app.post("/api/settings")
def api_save_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
    return save_settings(req.updates)


@app.get("/api/ffmpeg-status")
def api_ffmpeg_status() -> dict[str, Any]:
    return get_ffmpeg_status()


@app.get("/api/cs2-paths")
def api_cs2_paths() -> dict[str, str]:
    return find_cs2_paths()


@app.post("/api/open-output")
def api_open_output() -> dict[str, Any]:
    settings = load_settings()
    out_dir = Path(settings.get("output_dir") or OUTPUT_DIR)
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        if sys.platform == "win32":
            os.startfile(str(out_dir))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(out_dir)])
        else:
            subprocess.Popen(["xdg-open", str(out_dir)])
        return {"ok": True, "path": str(out_dir)}
    except OSError as exc:
        return {"ok": False, "path": str(out_dir), "error": str(exc)}


@app.post("/api/upload-demo")
async def api_upload_demo(file: UploadFile = File(...)) -> dict[str, Any]:
    ensure_dirs()
    filename = Path(file.filename or "demo.dem").name
    dest = DEMOS_DIR / filename
    try:
        with dest.open("wb") as fout:
            shutil.copyfileobj(file.file, fout)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"Не удалось сохранить файл: {exc}") from exc

    try:
        parsed = parse_demo_file(dest)
    except DemoScanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    _DEMO_STORE[parsed["id"]] = parsed
    return _demo_summary(parsed)


@app.post("/api/load-demo")
def api_load_demo(req: DemoPathRequest) -> dict[str, Any]:
    try:
        parsed = parse_demo_file(req.demo_path)
    except DemoScanError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _DEMO_STORE[parsed["id"]] = parsed
    return _demo_summary(parsed)


@app.post("/api/scan-folder")
def api_scan_folder(req: FolderScanRequest) -> dict[str, Any]:
    return scan_folder(req.folder_path)


@app.post("/api/batch-queue")
def api_batch_queue(req: BatchQueueRequest) -> dict[str, Any]:
    save_settings({"batch_min_threshold": req.min_threshold})
    scan = scan_folder(req.folder_path)
    items: list[dict[str, Any]] = []
    for demo_info in scan.get("demos", []):
        try:
            parsed = parse_demo_file(demo_info["source_path"])
            _DEMO_STORE[parsed["id"]] = parsed
            raw_hl = detect_highlights(
                parsed,
                steamid64=req.steamid64,
                kill_window_sec=req.kill_window_sec,
            )
            filtered = filter_by_threshold(raw_hl, req.min_threshold)
            items.append({
                "demo_id": parsed["id"],
                "file_name": parsed["file_name"],
                "map_name": parsed["map_name"],
                "clips_count": len(filtered),
                "clips": filtered,
            })
        except DemoScanError as exc:
            scan.setdefault("errors", []).append(str(exc))
    return {"items": items, "errors": scan.get("errors", [])}


def _demo_summary(parsed: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": parsed["id"],
        "file_name": parsed["file_name"],
        "source_path": parsed["source_path"],
        "map_name": parsed["map_name"],
        "total_rounds": parsed["total_rounds"],
        "total_kills": parsed["total_kills"],
        "tick_rate": parsed["tick_rate"],
        "players": parsed["players"],
        "capabilities": parsed["capabilities"],
    }


def _get_demo(demo_id: str) -> dict[str, Any]:
    demo = _DEMO_STORE.get(demo_id)
    if not demo:
        raise HTTPException(
            status_code=404,
            detail="Демка не найдена в текущей сессии. Загрузите файл заново.",
        )
    return demo


def _persist_export_settings(req: ExportRequest, out_dir: Path) -> None:
    save_settings({
        "aspect_mode": req.aspect_mode,
        "input_width": req.input_width,
        "input_height": req.input_height,
        "fps": req.fps,
        "use_nvenc": req.use_nvenc,
        "show_overlay_badge": req.show_overlay_badge,
        "output_dir": str(out_dir),
        "cs2_path": req.cs2_path,
        "cs2_csgo_dir": req.cs2_csgo_dir,
        "cs2_cfg_dir": req.cs2_cfg_dir,
        "fx_hide_hud": req.fx_hide_hud,
        "fx_speedramp": req.fx_speedramp,
        "speedramp_threshold_sec": req.speedramp_threshold_sec,
        "speedramp_factor": req.speedramp_factor,
        "fx_micro_zoom": req.fx_micro_zoom,
        "fx_music": req.fx_music,
        "music_path": req.music_path,
        "music_volume": req.music_volume,
        "music_ducking": req.music_ducking,
        "fx_killfeed_crop": req.fx_killfeed_crop,
        "fx_color_grade": req.fx_color_grade,
        "fx_fade": req.fx_fade,
        "fx_concat_montage": req.fx_concat_montage,
        "fx_generate_cover": req.fx_generate_cover,
        "keep_raw_mkv": req.keep_raw_mkv,
    })


@app.post("/api/highlights")
def api_highlights(req: HighlightsRequest) -> dict[str, Any]:
    demo = _get_demo(req.demo_id)
    save_settings({
        "last_steamid64": req.steamid64,
        "last_player_name": req.player_name,
        "kill_window_sec": req.kill_window_sec,
        "pre_pad_sec": req.pre_pad_sec,
        "post_pad_sec": req.post_pad_sec,
        "opening_window_sec": req.opening_window_sec,
    })
    highlights = detect_highlights(
        demo,
        steamid64=req.steamid64,
        kill_window_sec=req.kill_window_sec,
        pre_pad_sec=req.pre_pad_sec,
        post_pad_sec=req.post_pad_sec,
        opening_window_sec=req.opening_window_sec,
        weapon_filter=req.weapon_filter,
    )
    return {
        "demo_id": req.demo_id,
        "map_name": demo["map_name"],
        "capabilities": demo["capabilities"],
        "count": len(highlights),
        "highlights": highlights,
    }


@app.post("/api/export/cfg")
def api_export_cfg(req: ExportRequest) -> dict[str, Any]:
    demo = _get_demo(req.demo_id)
    selected = [c for c in req.clips if c.get("selected", True)]
    content = generate_cs2_cfg(
        demo_name=demo["file_name"],
        clips=selected,
        player_name=req.player_name,
        steamid64=req.steamid64,
        hide_hud=req.fx_hide_hud,
    )
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    out_path = write_export_file(content, out_dir / "highlights.cfg")
    return {"path": str(out_path), "content": content, "clips_count": len(selected)}


@app.post("/api/export/vdm")
def api_export_vdm(req: ExportRequest) -> dict[str, Any]:
    demo = _get_demo(req.demo_id)
    selected = [c for c in req.clips if c.get("selected", True)]
    content = generate_vdm(demo_path=demo["demo_path"], clips=selected)
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    stem = Path(demo["demo_path"]).stem
    out_path = write_export_file(content, out_dir / f"{stem}.vdm")
    return {"path": str(out_path), "content": content, "clips_count": len(selected)}


@app.post("/api/export/ffmpeg-plan")
def api_export_ffmpeg_plan(req: ExportRequest) -> dict[str, Any]:
    demo = _get_demo(req.demo_id)
    selected = [c for c in req.clips if c.get("selected", True)]
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    _persist_export_settings(req, out_dir)

    commands: list[dict[str, Any]] = []
    tick_rate = float(demo.get("tick_rate") or 64.0)
    for idx, clip in enumerate(selected, start=1):
        label = clip.get("label", "CLIP")
        round_num = clip.get("round", 0)
        map_name = demo.get("map_name", "map")
        out_file = out_dir / f"{idx:02d}_{map_name}_R{round_num}_{label}.mp4"
        overlay = f"{label}  •  {map_name}" if req.show_overlay_badge else None
        start_tick = int(clip.get("start_tick", 0))
        kill_times_sec = [
            max(0.0, (int(t) - start_tick) / tick_rate)
            for t in clip.get("kill_ticks", [])
        ]
        cmd = build_encode_command(
            input_path=out_dir / f"raw_capture_{idx:02d}.mkv",
            output_path=out_file,
            input_width=req.input_width,
            input_height=req.input_height,
            aspect_mode=req.aspect_mode,
            fps=req.fps,
            prefer_nvenc=req.use_nvenc,
            duration_sec=float(clip.get("duration_sec", 0) or 0) or None,
            overlay_text=overlay,
            fx_fade=req.fx_fade,
            fx_color_grade=req.fx_color_grade,
            fx_killfeed_crop=req.fx_killfeed_crop,
            fx_micro_zoom=req.fx_micro_zoom,
            kill_times_sec=kill_times_sec,
            fx_speedramp=req.fx_speedramp,
            speedramp_threshold_sec=req.speedramp_threshold_sec,
            speedramp_factor=req.speedramp_factor,
            fx_music=req.fx_music,
            music_path=req.music_path,
            music_volume=req.music_volume,
            music_ducking=req.music_ducking,
        )
        commands.append({
            "clip_id": clip.get("id", f"clip-{idx:03d}"),
            "output_file": str(out_file),
            "command": " ".join(cmd),
            "args": cmd,
        })
    return {
        "ffmpeg": get_ffmpeg_status(),
        "commands": commands,
    }


@app.post("/api/record/start")
def api_record_start(req: ExportRequest) -> dict[str, Any]:
    demo = _get_demo(req.demo_id)
    selected = [c for c in req.clips if c.get("selected", True)]
    out_dir = Path(req.output_dir) if req.output_dir else OUTPUT_DIR
    _persist_export_settings(req, out_dir)
    return recorder.start_recording(
        demo_path=demo["demo_path"],
        clips=selected,
        output_dir=out_dir,
        cs2_path=req.cs2_path,
        cs2_csgo_dir=req.cs2_csgo_dir,
        cs2_cfg_dir=req.cs2_cfg_dir,
        player_name=req.player_name,
        steamid64=req.steamid64,
        options=req.model_dump(),
    )


@app.post("/api/record/stop")
def api_record_stop() -> dict[str, Any]:
    return recorder.stop_all()


@app.get("/api/record/status")
@app.get("/api/recording-status")
def api_record_status() -> dict[str, Any]:
    return recorder.get_status()


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health", response_class=PlainTextResponse)
def health() -> str:
    return "ok"


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
