"""Highlight detection, kill grouping, tick math, and weapon filtering."""

from __future__ import annotations

from typing import Any

RIFLES = {
    "ak47",
    "m4a1",
    "m4a1_silencer",
    "m4a4",
    "aug",
    "sg556",
    "famas",
    "galilar",
    "ssg08",
}

SNIPER_AWP = {"awp"}

PISTOLS = {
    "glock",
    "usp_silencer",
    "hkp2000",
    "p250",
    "fiveseven",
    "tec9",
    "cz75a",
    "elite",
    "revolver",
    "deagle",
}

DEAGLE = {"deagle"}


def classify_weapon(weapon: str) -> str:
    """Map a CS2 weapon name to a filter category."""
    w = (weapon or "").strip().lower()
    if w in SNIPER_AWP:
        return "awp"
    if w in DEAGLE:
        return "deagle"
    if w in PISTOLS:
        return "pistols"
    if w in RIFLES:
        return "rifles"
    return "other"


def matches_weapon_filter(weapons: list[str], weapon_filter: str) -> bool:
    """Return True if a clip's weapons satisfy the requested filter."""
    filt = (weapon_filter or "all").strip().lower()
    if filt == "all":
        return True
    categories = {classify_weapon(w) for w in weapons}
    if filt == "pistols":
        return bool(categories & {"pistols", "deagle"})
    return filt in categories


def _is_valid_kill_by_player(kill: dict[str, Any], steamid64: str) -> bool:
    if str(kill.get("attacker_steamid", "")) != str(steamid64):
        return False
    victim_sid = str(kill.get("victim_steamid", ""))
    if victim_sid and victim_sid == str(steamid64):
        return False
    a_team = int(kill.get("attacker_team", 0) or 0)
    v_team = int(kill.get("victim_team", 0) or 0)
    if a_team > 0 and v_team > 0 and a_team == v_team:
        return False
    return True


def _compute_round_scores(round_ends: list[dict[str, Any]]) -> dict[int, str]:
    """Build a simple round->score string map (e.g. 'CT 4:3 T') before each round starts."""
    ct_score = 0
    t_score = 0
    scores: dict[int, str] = {}
    for re in sorted(round_ends, key=lambda x: int(x.get("round", 0))):
        r = int(re.get("round", 0))
        scores[r] = f"CT {ct_score}:{t_score} T"
        winner = str(re.get("winner", "")).strip().upper()
        if winner in ("CT", "3"):
            ct_score += 1
        elif winner in ("T", "2"):
            t_score += 1
    return scores


def _detect_round_clutch(
    round_kills: list[dict[str, Any]],
    steamid64: str,
    round_winner: str,
) -> int:
    """Return clutch size (2..5) if player won a 1vN situation in this round, else 0."""
    if not round_kills:
        return 0

    player_team = 0
    for k in round_kills:
        if str(k.get("attacker_steamid")) == str(steamid64):
            player_team = int(k.get("attacker_team", 0) or 0)
            break
        if str(k.get("victim_steamid")) == str(steamid64):
            player_team = int(k.get("victim_team", 0) or 0)
            break
    if player_team <= 0:
        return 0

    # Check if player's team won the round (when winner info is available)
    winner_norm = str(round_winner or "").strip().upper()
    if winner_norm:
        won = (player_team == 3 and winner_norm in ("CT", "3")) or (
            player_team == 2 and winner_norm in ("T", "2")
        )
        if not won:
            return 0

    # Track alive counts per team relative to initial unique players seen in the round
    allies: set[str] = set()
    enemies: set[str] = set()
    for k in round_kills:
        for sid_key, team_key in (
            ("attacker_steamid", "attacker_team"),
            ("victim_steamid", "victim_team"),
        ):
            sid = str(k.get(sid_key, ""))
            team = int(k.get(team_key, 0) or 0)
            if not sid or team <= 0:
                continue
            if team == player_team:
                allies.add(sid)
            else:
                enemies.add(sid)

    if len(allies) < 2 or not enemies:
        return 0

    dead_allies: set[str] = set()
    dead_enemies: set[str] = set()
    max_clutch = 0
    for k in sorted(round_kills, key=lambda x: int(x.get("tick", 0))):
        victim = str(k.get("victim_steamid", ""))
        v_team = int(k.get("victim_team", 0) or 0)
        if v_team == player_team:
            dead_allies.add(victim)
        elif v_team > 0:
            dead_enemies.add(victim)

        alive_allies = allies - dead_allies
        alive_enemies = enemies - dead_enemies
        if (
            len(alive_allies) == 1
            and str(steamid64) in alive_allies
            and len(alive_enemies) >= 2
        ):
            max_clutch = max(max_clutch, len(alive_enemies))

    return min(max_clutch, 5)


def merge_tick_segments(
    kill_ticks: list[int],
    tick_rate: float = 64.0,
    pre_pad_sec: float = 3.5,
    post_pad_sec: float = 2.5,
    max_gap_sec: float = 8.0,
) -> list[dict[str, int]]:
    """Split kills into contiguous playback segments, merging gaps <= max_gap_sec."""
    if not kill_ticks:
        return []
    ticks = sorted(int(t) for t in kill_ticks)
    pre_ticks = int(round(pre_pad_sec * tick_rate))
    post_ticks = int(round(post_pad_sec * tick_rate))
    max_gap_ticks = int(round(max_gap_sec * tick_rate))

    segments: list[dict[str, int]] = []
    cur_start = max(0, ticks[0] - pre_ticks)
    cur_end = ticks[0] + post_ticks
    last_kill = ticks[0]

    for t in ticks[1:]:
        if (t - last_kill) <= max_gap_ticks:
            cur_end = t + post_ticks
        else:
            segments.append({"start_tick": cur_start, "end_tick": cur_end})
            cur_start = max(0, t - pre_ticks)
            cur_end = t + post_ticks
        last_kill = t

    segments.append({"start_tick": cur_start, "end_tick": cur_end})
    return segments


def detect_highlights(
    demo_data: dict[str, Any],
    steamid64: str,
    kill_window_sec: float = 12.0,
    pre_pad_sec: float = 3.5,
    post_pad_sec: float = 2.5,
    opening_window_sec: float = 20.0,
    tick_rate: float | None = None,
    weapon_filter: str = "all",
) -> list[dict[str, Any]]:
    """Detect and rank CS2 highlights for the selected SteamID64."""
    kills = demo_data.get("kills", [])
    round_ends = demo_data.get("round_ends", [])
    round_freeze_ends = demo_data.get("round_freeze_ends", [])
    map_name = str(demo_data.get("map_name", "unknown"))
    tr = float(tick_rate or demo_data.get("tick_rate") or 64.0)
    pre_ticks = int(round(pre_pad_sec * tr))
    post_ticks = int(round(post_pad_sec * tr))
    window_ticks = int(round(kill_window_sec * tr))
    opening_ticks = int(round(opening_window_sec * tr))

    # Group all kills by round for clutch & opening-kill detection
    all_by_round: dict[int, list[dict[str, Any]]] = {}
    for k in kills:
        r = int(k.get("round", 1))
        all_by_round.setdefault(r, []).append(k)

    freeze_by_round: dict[int, int] = {}
    for rfe in round_freeze_ends:
        r = int(rfe.get("round", 1))
        freeze_by_round[r] = int(rfe.get("tick", 0))

    winner_by_round: dict[int, str] = {}
    for re in round_ends:
        r = int(re.get("round", 1))
        winner_by_round[r] = str(re.get("winner", ""))

    scores_by_round = _compute_round_scores(round_ends)

    highlights: list[dict[str, Any]] = []
    clip_counter = 1

    for round_num in sorted(all_by_round.keys()):
        round_all = sorted(all_by_round[round_num], key=lambda x: int(x.get("tick", 0)))
        player_kills = [k for k in round_all if _is_valid_kill_by_player(k, steamid64)]
        if not player_kills:
            continue

        round_start_tick = freeze_by_round.get(round_num)
        if round_start_tick is None and round_all:
            round_start_tick = int(round_all[0].get("tick", 0))

        first_kill_in_round_tick = int(round_all[0].get("tick", 0))
        clutch_n = _detect_round_clutch(
            round_all, steamid64, winner_by_round.get(round_num, "")
        )

        # Group player's kills within kill_window_sec
        clusters: list[list[dict[str, Any]]] = []
        cur: list[dict[str, Any]] = [player_kills[0]]
        for k in player_kills[1:]:
            if int(k.get("tick", 0)) - int(cur[-1].get("tick", 0)) <= window_ticks:
                cur.append(k)
            else:
                clusters.append(cur)
                cur = [k]
        clusters.append(cur)

        for cluster in clusters:
            kcount = len(cluster)
            first_tick = int(cluster[0].get("tick", 0))
            last_tick = int(cluster[-1].get("tick", 0))
            is_opening = (
                first_tick == first_kill_in_round_tick
                and round_start_tick is not None
                and (first_tick - round_start_tick) <= opening_ticks
            )

            # Determine label & whether it qualifies as a highlight
            tags: list[str] = []
            if kcount >= 5:
                label = "ACE"
                base_score = 100
            elif kcount == 4:
                label = "4K"
                base_score = 80
            elif kcount == 3:
                label = "3K"
                base_score = 60
            elif kcount == 2:
                label = "2K"
                base_score = 35
            elif is_opening:
                label = "ENTRY"
                base_score = 25
            elif clutch_n >= 2:
                label = f"1v{clutch_n}"
                base_score = 45 + clutch_n * 8
            else:
                continue

            if is_opening and label != "ENTRY":
                tags.append("ENTRY")
            if clutch_n >= 2:
                tags.append(f"1v{clutch_n}")

            headshots = sum(1 for k in cluster if k.get("headshot"))
            smoke_kills = sum(1 for k in cluster if k.get("thrusmoke"))
            blind_kills = sum(1 for k in cluster if k.get("attackerblind"))
            weapons = list(dict.fromkeys(str(k.get("weapon", "unknown")) for k in cluster))

            if not matches_weapon_filter(weapons, weapon_filter):
                continue

            if headshots > 0:
                tags.append(f"{headshots}HS")
            if smoke_kills > 0:
                tags.append("SMOKE")
            if blind_kills > 0:
                tags.append("BLIND")

            start_tick = max(0, first_tick - pre_ticks)
            end_tick = last_tick + post_ticks
            duration_sec = round((end_tick - start_tick) / tr, 2)

            # Spectacle score
            score = (
                base_score
                + headshots * 5
                + smoke_kills * 12
                + blind_kills * 12
                + (10 if is_opening else 0)
                + (clutch_n * 10 if clutch_n >= 2 else 0)
            )
            # Bonus for tighter multi-kill pace
            if kcount >= 2:
                spread_sec = max(0.5, (last_tick - first_tick) / tr)
                score += int(max(0, 12 - spread_sec))

            kill_ticks = [int(k.get("tick", 0)) for k in cluster]
            best_kill = max(
                cluster,
                key=lambda k: (
                    2 if k.get("thrusmoke") else 0
                ) + (
                    2 if k.get("attackerblind") else 0
                ) + (
                    1 if k.get("headshot") else 0
                ),
            )
            best_kill_tick = int(best_kill.get("tick", first_tick))

            highlights.append({
                "id": f"clip-{clip_counter:03d}",
                "map_name": map_name,
                "round": round_num,
                "score_text": scores_by_round.get(round_num, ""),
                "label": label,
                "tags": tags,
                "kills": kcount,
                "headshots": headshots,
                "smoke_kills": smoke_kills,
                "blind_kills": blind_kills,
                "weapons": weapons,
                "primary_weapon": weapons[0] if weapons else "unknown",
                "first_kill_tick": first_tick,
                "last_kill_tick": last_tick,
                "kill_ticks": kill_ticks,
                "best_kill_tick": best_kill_tick,
                "start_tick": start_tick,
                "end_tick": end_tick,
                "duration_sec": duration_sec,
                "segments": merge_tick_segments(
                    kill_ticks,
                    tick_rate=tr,
                    pre_pad_sec=pre_pad_sec,
                    post_pad_sec=post_pad_sec,
                ),
                "gototick_cmd": f"demo_gototick {start_tick}",
                "spectacle_score": score,
                "selected": True,
            })
            clip_counter += 1

    highlights = merge_round_highlights(highlights, tick_rate=tr, max_gap_sec=12.0)
    highlights.sort(key=lambda h: (-h["spectacle_score"], h["round"], h["start_tick"]))
    return highlights


_LABEL_PRIORITY = {
    "ACE": 100,
    "4K": 80,
    "3K": 60,
    "1v5": 58,
    "1v4": 54,
    "1v3": 50,
    "1v2": 46,
    "2K": 35,
    "ENTRY": 25,
}


def merge_round_highlights(
    highlights: list[dict[str, Any]],
    *,
    tick_rate: float = 64.0,
    max_gap_sec: float = 12.0,
) -> list[dict[str, Any]]:
    """Merge overlapping or adjacent highlights in the same round into a single clip."""
    if len(highlights) <= 1:
        return list(highlights)

    max_gap_ticks = int(round(max_gap_sec * tick_rate))
    ordered = sorted(highlights, key=lambda h: (int(h.get("round", 0)), int(h.get("start_tick", 0))))
    merged: list[dict[str, Any]] = [dict(ordered[0])]

    for cur in ordered[1:]:
        prev = merged[-1]
        same_round = int(cur.get("round", 0)) == int(prev.get("round", 0))
        gap = int(cur.get("start_tick", 0)) - int(prev.get("end_tick", 0))
        if same_round and gap <= max_gap_ticks:
            prev["start_tick"] = min(int(prev.get("start_tick", 0)), int(cur.get("start_tick", 0)))
            prev["end_tick"] = max(int(prev.get("end_tick", 0)), int(cur.get("end_tick", 0)))
            prev["first_kill_tick"] = min(
                int(prev.get("first_kill_tick", prev["start_tick"])),
                int(cur.get("first_kill_tick", cur["start_tick"])),
            )
            prev["last_kill_tick"] = max(
                int(prev.get("last_kill_tick", prev["end_tick"])),
                int(cur.get("last_kill_tick", cur["end_tick"])),
            )
            prev["duration_sec"] = round((prev["end_tick"] - prev["start_tick"]) / tick_rate, 2)
            prev["gototick_cmd"] = f"demo_gototick {prev['start_tick']}"
            prev["kill_ticks"] = sorted(
                set(prev.get("kill_ticks", [])) | set(cur.get("kill_ticks", []))
            )
            prev["kills"] = max(int(prev.get("kills", 0)), int(cur.get("kills", 0)))
            prev["headshots"] = max(int(prev.get("headshots", 0)), int(cur.get("headshots", 0)))
            prev["smoke_kills"] = max(int(prev.get("smoke_kills", 0)), int(cur.get("smoke_kills", 0)))
            prev["blind_kills"] = max(int(prev.get("blind_kills", 0)), int(cur.get("blind_kills", 0)))
            prev["weapons"] = list(dict.fromkeys(list(prev.get("weapons", [])) + list(cur.get("weapons", []))))
            prev["tags"] = list(dict.fromkeys(list(prev.get("tags", [])) + list(cur.get("tags", []))))
            prev["spectacle_score"] = max(int(prev.get("spectacle_score", 0)), int(cur.get("spectacle_score", 0)))

            prev_prio = _LABEL_PRIORITY.get(str(prev.get("label", "")), 0)
            cur_prio = _LABEL_PRIORITY.get(str(cur.get("label", "")), 0)
            if cur_prio > prev_prio:
                prev["label"] = cur["label"]
        else:
            merged.append(dict(cur))

    return merged


def filter_by_threshold(
    highlights: list[dict[str, Any]],
    min_threshold: str = "2K+",
) -> list[dict[str, Any]]:
    """Filter highlights by minimum batch threshold (2K+, 3K+, 4K+, ACE, Клатчи)."""
    norm = (min_threshold or "2K+").strip().upper()
    if norm in ("2K+", "2K"):
        return [h for h in highlights if int(h.get("kills", 0)) >= 2 or any(str(t).startswith("1v") for t in h.get("tags", []))]
    if norm in ("3K+", "3K"):
        return [h for h in highlights if int(h.get("kills", 0)) >= 3]
    if norm in ("4K+", "4K"):
        return [h for h in highlights if int(h.get("kills", 0)) >= 4]
    if norm == "ACE":
        return [h for h in highlights if int(h.get("kills", 0)) >= 5 or h.get("label") == "ACE"]
    if norm in ("КЛАТЧИ", "CLUTCH", "CLUTCHES"):
        return [
            h
            for h in highlights
            if str(h.get("label", "")).startswith("1v")
            or any(str(t).startswith("1v") for t in h.get("tags", []))
        ]
    return list(highlights)
