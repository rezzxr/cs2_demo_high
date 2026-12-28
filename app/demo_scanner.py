"""Demo archive extraction and CS2 .dem parsing via demoparser2."""

from __future__ import annotations

import bz2
import gzip
import hashlib
import shutil
from pathlib import Path
from typing import Any

from app.config import CACHE_DIR, ensure_dirs, load_cache, save_cache

SUPPORTED_EXTENSIONS = (".dem", ".gz", ".bz2", ".zst")


class DemoScanError(Exception):
    """Raised when a demo file cannot be extracted or parsed cleanly."""


def _is_supported_file(path: Path) -> bool:
    name = path.name.lower()
    return any(name.endswith(ext) for ext in SUPPORTED_EXTENSIONS)


def _file_signature(path: Path) -> str:
    stat = path.stat()
    raw = f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def decompress_if_needed(src_path: Path, cache_dir: Path | None = None) -> Path:
    """Return a path to an uncompressed .dem file, extracting .gz/.bz2/.zst if needed."""
    src_path = Path(src_path)
    if not src_path.exists() or not src_path.is_file():
        raise DemoScanError(f"Файл не найден: {src_path.name}")
    if src_path.stat().st_size == 0:
        raise DemoScanError(f"Файл пуст (0 байт): {src_path.name}")

    name_lower = src_path.name.lower()
    if name_lower.endswith(".dem"):
        return src_path

    if cache_dir is None:
        ensure_dirs()
        cache_dir = CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)

    sig = _file_signature(src_path)
    out_name = src_path.stem
    if not out_name.lower().endswith(".dem"):
        out_name = f"{out_name}.dem"
    dest = cache_dir / f"{sig}_{out_name}"
    if dest.exists() and dest.stat().st_size > 0:
        return dest

    tmp = dest.with_suffix(".tmp")
    try:
        if name_lower.endswith(".gz"):
            with gzip.open(src_path, "rb") as fin, tmp.open("wb") as fout:
                shutil.copyfileobj(fin, fout, length=1024 * 1024)
        elif name_lower.endswith(".bz2"):
            with bz2.open(src_path, "rb") as fin, tmp.open("wb") as fout:
                shutil.copyfileobj(fin, fout, length=1024 * 1024)
        elif name_lower.endswith(".zst"):
            try:
                import zstandard as zstd
            except ImportError as exc:
                raise DemoScanError(
                    "Для распаковки .zst нужен пакет zstandard (pip install zstandard)."
                ) from exc
            with src_path.open("rb") as fin, tmp.open("wb") as fout:
                dctx = zstd.ZstdDecompressor()
                dctx.copy_stream(fin, fout)
        else:
            raise DemoScanError(f"Неподдерживаемый формат файла: {src_path.name}")

        if tmp.stat().st_size == 0:
            raise DemoScanError(f"Архив распаковался в пустой файл: {src_path.name}")
        tmp.replace(dest)
        return dest
    except DemoScanError:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise
    except Exception as exc:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        raise DemoScanError(f"Битый или недокачанный архив {src_path.name}: {exc}") from exc


def _safe_str(val: Any) -> str:
    if val is None:
        return ""
    text = str(val)
    return "" if text.lower() in ("nan", "none", "<na>") else text


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        if val is None:
            return default
        if isinstance(val, bool):
            return int(val)
        return int(float(val))
    except (ValueError, TypeError):
        return default


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        if val is None:
            return default
        return float(val)
    except (ValueError, TypeError):
        return default


def _safe_bool(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    return str(val).strip().lower() in ("true", "1", "yes")


def _df_to_records(df: Any) -> tuple[list[dict[str, Any]], set[str]]:
    if df is None:
        return [], set()
    if hasattr(df, "columns"):
        cols = set(str(c) for c in df.columns)
    else:
        return [], set()
    if hasattr(df, "empty") and df.empty:
        return [], cols
    if hasattr(df, "to_dict"):
        return df.to_dict(orient="records"), cols
    return [], cols


def _parse_event_safe(parser: Any, event_name: str, player_props: list[str] | None = None, other_props: list[str] | None = None) -> tuple[list[dict[str, Any]], set[str]]:
    """Call parser.parse_event safely with graceful fallback if optional props fail."""
    attempts = [
        (player_props, other_props),
        (None, other_props),
        (None, None),
    ]
    for p_props, o_props in attempts:
        try:
            kwargs: dict[str, Any] = {}
            if p_props:
                kwargs["player"] = p_props
            if o_props:
                kwargs["other"] = o_props
            df = parser.parse_event(event_name, **kwargs)
            return _df_to_records(df)
        except Exception:
            continue
    return [], set()


def parse_demo_file(path: str | Path, use_cache: bool = True) -> dict[str, Any]:
    """Parse a CS2 .dem (or compressed archive) into a normalized JSON-serializable dict."""
    src_path = Path(path)
    if not src_path.exists():
        raise DemoScanError(f"Файл не найден: {src_path}")

    sig = _file_signature(src_path)
    if use_cache:
        cache = load_cache()
        if sig in cache:
            return cache[sig]

    dem_path = decompress_if_needed(src_path)

    # Quick sanity check: CS2 Source 2 demos start with "PBDEMS2"
    try:
        with dem_path.open("rb") as fh:
            magic = fh.read(8)
    except OSError as exc:
        raise DemoScanError(f"Не удалось прочитать {src_path.name}: {exc}") from exc

    if len(magic) < 8 or not magic.startswith(b"PBDEMS2"):
        raise DemoScanError(
            f"Файл {src_path.name} не похож на корректную демку CS2 (неверный заголовок или недокачанный файл)."
        )

    try:
        from demoparser2 import DemoParser
    except ImportError as exc:
        raise DemoScanError(
            "Пакет demoparser2 не установлен. Установите зависимости через requirements.txt."
        ) from exc

    try:
        parser = DemoParser(str(dem_path))
        header = parser.parse_header() or {}
    except Exception as exc:
        raise DemoScanError(f"Ошибка чтения заголовка {src_path.name}: {exc}") from exc

    map_name = _safe_str(header.get("map_name")) or "unknown"
    server_name = _safe_str(header.get("server_name"))

    try:
        available_events = set(parser.list_game_events() or [])
    except Exception:
        available_events = set()

    # Player info
    players_map: dict[str, dict[str, Any]] = {}
    try:
        player_df = parser.parse_player_info()
        player_rows, _ = _df_to_records(player_df)
        for row in player_rows:
            steamid = _safe_str(row.get("steamid") or row.get("user_steamid"))
            name = _safe_str(row.get("name") or row.get("user_name"))
            if not steamid and not name:
                continue
            key = steamid or name
            players_map[key] = {
                "steamid": steamid,
                "name": name or steamid,
                "team_number": _safe_int(row.get("team_number") or row.get("team_num"), 0),
                "kills": 0,
                "deaths": 0,
                "headshots": 0,
            }
    except Exception:
        pass

    # Events: player_death
    death_rows: list[dict[str, Any]] = []
    death_cols: set[str] = set()
    if not available_events or "player_death" in available_events:
        death_rows, death_cols = _parse_event_safe(
            parser,
            "player_death",
            player_props=["team_num"],
            other_props=["total_rounds_played", "game_time", "is_warmup_period"],
        )

    capabilities = {
        "headshot": "headshot" in death_cols,
        "thrusmoke": "thrusmoke" in death_cols,
        "attackerblind": "attackerblind" in death_cols,
        "penetrated": "penetrated" in death_cols,
        "noscope": "noscope" in death_cols,
        "round_start": "round_start" in available_events,
        "round_end": "round_end" in available_events,
        "round_freeze_end": "round_freeze_end" in available_events,
    }

    kills: list[dict[str, Any]] = []
    for row in death_rows:
        if _safe_bool(row.get("is_warmup_period")):
            continue
        attacker_sid = _safe_str(row.get("attacker_steamid"))
        attacker_name = _safe_str(row.get("attacker_name"))
        victim_sid = _safe_str(row.get("user_steamid"))
        victim_name = _safe_str(row.get("user_name"))
        tick = _safe_int(row.get("tick"), 0)
        round_num = _safe_int(row.get("total_rounds_played"), 0) + 1
        weapon = _safe_str(row.get("weapon")).lower()
        hs = _safe_bool(row.get("headshot")) if capabilities["headshot"] else False
        smoke = _safe_bool(row.get("thrusmoke")) if capabilities["thrusmoke"] else False
        blind = _safe_bool(row.get("attackerblind")) if capabilities["attackerblind"] else False
        wallbang = _safe_int(row.get("penetrated"), 0) > 0 if capabilities["penetrated"] else False
        noscope = _safe_bool(row.get("noscope")) if capabilities["noscope"] else False

        attacker_team = _safe_int(row.get("attacker_team_num"), 0)
        victim_team = _safe_int(row.get("user_team_num"), 0)

        kill_event = {
            "tick": tick,
            "round": round_num,
            "game_time": _safe_float(row.get("game_time"), 0.0),
            "attacker_steamid": attacker_sid,
            "attacker_name": attacker_name,
            "attacker_team": attacker_team,
            "victim_steamid": victim_sid,
            "victim_name": victim_name,
            "victim_team": victim_team,
            "weapon": weapon,
            "headshot": hs,
            "thrusmoke": smoke,
            "attackerblind": blind,
            "penetrated": wallbang,
            "noscope": noscope,
        }
        kills.append(kill_event)

        # Update player stats (ignore suicides / teamkills when both team numbers are known)
        is_teamkill = (
            attacker_sid
            and victim_sid
            and attacker_sid == victim_sid
        ) or (attacker_team > 0 and victim_team > 0 and attacker_team == victim_team)

        if attacker_sid and not is_teamkill:
            if attacker_sid not in players_map:
                players_map[attacker_sid] = {
                    "steamid": attacker_sid,
                    "name": attacker_name or attacker_sid,
                    "team_number": attacker_team,
                    "kills": 0,
                    "deaths": 0,
                    "headshots": 0,
                }
            players_map[attacker_sid]["kills"] += 1
            if hs:
                players_map[attacker_sid]["headshots"] += 1
        if victim_sid:
            if victim_sid not in players_map:
                players_map[victim_sid] = {
                    "steamid": victim_sid,
                    "name": victim_name or victim_sid,
                    "team_number": victim_team,
                    "kills": 0,
                    "deaths": 0,
                    "headshots": 0,
                }
            players_map[victim_sid]["deaths"] += 1

    # Round start / freeze_end / end events
    rounds: list[dict[str, Any]] = []
    if capabilities["round_freeze_end"]:
        rfe_rows, _ = _parse_event_safe(
            parser, "round_freeze_end", other_props=["total_rounds_played"]
        )
        for row in rfe_rows:
            rounds.append({
                "type": "freeze_end",
                "tick": _safe_int(row.get("tick"), 0),
                "round": _safe_int(row.get("total_rounds_played"), 0) + 1,
            })

    round_ends: list[dict[str, Any]] = []
    if capabilities["round_end"]:
        re_rows, _ = _parse_event_safe(
            parser, "round_end", other_props=["total_rounds_played"]
        )
        for row in re_rows:
            round_ends.append({
                "tick": _safe_int(row.get("tick"), 0),
                "round": _safe_int(row.get("total_rounds_played"), 0) + 1,
                "winner": _safe_str(row.get("winner")),
                "reason": _safe_str(row.get("reason")),
            })

    players = sorted(
        players_map.values(),
        key=lambda p: (p["kills"], p["headshots"], p["name"]),
        reverse=True,
    )

    result: dict[str, Any] = {
        "id": sig,
        "source_path": str(src_path.resolve()),
        "demo_path": str(dem_path.resolve()),
        "file_name": src_path.name,
        "map_name": map_name,
        "server_name": server_name,
        "tick_rate": 64.0,
        "players": players,
        "kills": kills,
        "round_freeze_ends": rounds,
        "round_ends": round_ends,
        "capabilities": capabilities,
        "total_rounds": max((k["round"] for k in kills), default=0),
        "total_kills": len(kills),
    }

    if use_cache:
        cache = load_cache()
        cache[sig] = result
        save_cache(cache)

    return result


def scan_folder(folder_path: str | Path) -> dict[str, Any]:
    """Scan a folder for CS2 demo files, skipping corrupt ones with clear messages."""
    folder = Path(folder_path)
    if not folder.exists() or not folder.is_dir():
        return {"demos": [], "errors": [f"Папка не найдена: {folder}"]}

    demos: list[dict[str, Any]] = []
    errors: list[str] = []
    for entry in sorted(folder.iterdir()):
        if not entry.is_file() or not _is_supported_file(entry):
            continue
        try:
            parsed = parse_demo_file(entry)
            demos.append({
                "id": parsed["id"],
                "file_name": parsed["file_name"],
                "source_path": parsed["source_path"],
                "map_name": parsed["map_name"],
                "total_rounds": parsed["total_rounds"],
                "total_kills": parsed["total_kills"],
                "players_count": len(parsed["players"]),
            })
        except DemoScanError as exc:
            errors.append(str(exc))
        except Exception as exc:
            errors.append(f"Не удалось обработать {entry.name}: {exc}")

    return {"demos": demos, "errors": errors}
