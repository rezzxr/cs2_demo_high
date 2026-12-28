"""Local JSON settings and demo cache storage."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
DEMOS_DIR = DATA_DIR / "demos"
OUTPUT_DIR = ROOT_DIR / "output"
SETTINGS_FILE = DATA_DIR / "settings.json"
CACHE_FILE = DATA_DIR / "cache.json"

DEFAULT_CS2_EXE = r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"
DEFAULT_CS2_CSGO_DIR = r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo"
DEFAULT_CS2_CFG_DIR = r"C:\Program Files (x86)\Steam\steamapps\common\Counter-Strike Global Offensive\game\csgo\cfg"

DEFAULT_SETTINGS: dict[str, Any] = {
    "last_steamid64": "",
    "last_player_name": "",
    "kill_window_sec": 12.0,
    "pre_pad_sec": 3.5,
    "post_pad_sec": 2.5,
    "opening_window_sec": 20.0,
    "tick_rate": 64.0,
    "aspect_mode": "9:16",
    "input_width": 1920,
    "input_height": 1080,
    "fps": 60,
    "use_nvenc": True,
    "show_overlay_badge": False,
    "output_dir": str(OUTPUT_DIR),
    "cs2_path": DEFAULT_CS2_EXE,
    "cs2_csgo_dir": DEFAULT_CS2_CSGO_DIR,
    "cs2_cfg_dir": DEFAULT_CS2_CFG_DIR,
    "audio_device": "",
    # Independent optional montage toggles (all off by default = clean clip)
    "fx_speedramp": False,
    "speedramp_threshold_sec": 2.2,
    "speedramp_factor": 3.0,
    "fx_micro_zoom": False,
    "fx_music": False,
    "music_path": "",
    "music_volume": 0.25,
    "music_ducking": True,
    "fx_killfeed_crop": False,
    "fx_color_grade": False,
    "fx_fade": False,
    "fx_hide_hud": False,
    "fx_concat_montage": False,
    "fx_generate_cover": False,
    "keep_raw_mkv": False,
    "batch_min_threshold": "2K+",
}


def ensure_dirs() -> None:
    """Ensure local data/cache/output directories exist."""
    for path in (DATA_DIR, CACHE_DIR, DEMOS_DIR, OUTPUT_DIR):
        path.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict[str, Any]:
    """Load settings from local JSON, falling back to defaults."""
    ensure_dirs()
    settings = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            raw = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                settings.update(raw)
        except (OSError, json.JSONDecodeError):
            pass
    return settings


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Merge updates into local settings JSON and return the saved dict."""
    ensure_dirs()
    settings = load_settings()
    for key, value in updates.items():
        if key in DEFAULT_SETTINGS:
            settings[key] = value
    SETTINGS_FILE.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return settings


def load_cache() -> dict[str, Any]:
    """Load demo parse cache from local JSON."""
    ensure_dirs()
    if CACHE_FILE.exists():
        try:
            raw = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, json.JSONDecodeError):
            pass
    return {}


def save_cache(cache: dict[str, Any]) -> None:
    """Persist demo parse cache to local JSON."""
    ensure_dirs()
    CACHE_FILE.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
