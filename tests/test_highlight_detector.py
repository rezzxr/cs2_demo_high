"""Tests for kill grouping, tick math, clutches, opening kills, and weapon filters."""

from app.highlight_detector import (
    classify_weapon,
    detect_highlights,
    merge_round_highlights,
    merge_tick_segments,
)


def _make_demo(kills, round_freeze_ends=None, round_ends=None):
    return {
        "map_name": "de_mirage",
        "tick_rate": 64.0,
        "kills": kills,
        "round_freeze_ends": round_freeze_ends or [],
        "round_ends": round_ends or [],
    }


def _kill(tick, rnd, attacker="76561198000000001", victim="76561198000000002", weapon="ak47",
          a_team=3, v_team=2, hs=False, smoke=False, blind=False):
    return {
        "tick": tick,
        "round": rnd,
        "attacker_steamid": attacker,
        "attacker_team": a_team,
        "victim_steamid": victim,
        "victim_team": v_team,
        "weapon": weapon,
        "headshot": hs,
        "thrusmoke": smoke,
        "attackerblind": blind,
    }


def test_detect_ace_and_tick_padding():
    base = 10000
    kills = [_kill(base + i * 128, 3, victim=f"v{i}", hs=(i % 2 == 0)) for i in range(5)]
    demo = _make_demo(kills, round_freeze_ends=[{"round": 3, "tick": base - 320}])
    hl = detect_highlights(demo, "76561198000000001", pre_pad_sec=3.5, post_pad_sec=2.5)
    assert len(hl) == 1
    clip = hl[0]
    assert clip["label"] == "ACE"
    assert clip["kills"] == 5
    assert clip["start_tick"] == base - int(3.5 * 64)
    assert clip["end_tick"] == (base + 4 * 128) + int(2.5 * 64)
    assert clip["gototick_cmd"] == f"demo_gototick {clip['start_tick']}"
    assert "3HS" in clip["tags"]
    assert "ENTRY" in clip["tags"]


def test_spectacle_sorting_order():
    kills = [
        # Round 1: 2K
        _kill(1000, 1, victim="v1"),
        _kill(1200, 1, victim="v2"),
        # Round 2: 4K with smoke & blind
        _kill(5000, 2, victim="v3", smoke=True),
        _kill(5100, 2, victim="v4", blind=True),
        _kill(5200, 2, victim="v5"),
        _kill(5300, 2, victim="v6"),
    ]
    hl = detect_highlights(_make_demo(kills), "76561198000000001")
    assert [c["label"] for c in hl] == ["4K", "2K"]
    assert hl[0]["spectacle_score"] > hl[1]["spectacle_score"]


def test_opening_kill_within_20s():
    kills = [_kill(1000 + 640, 1, victim="v1", weapon="awp")]
    demo = _make_demo(kills, round_freeze_ends=[{"round": 1, "tick": 1000}])
    hl = detect_highlights(demo, "76561198000000001", opening_window_sec=20.0)
    assert len(hl) == 1
    assert hl[0]["label"] == "ENTRY"


def test_won_clutch_1v2():
    kills = [
        # Ally dies first, leaving player 1v2
        _kill(2000, 4, attacker="e1", victim="ally1", a_team=2, v_team=3),
        _kill(2200, 4, attacker="p1", victim="e1", a_team=3, v_team=2),
        _kill(2400, 4, attacker="p1", victim="e2", a_team=3, v_team=2),
    ]
    demo = _make_demo(kills, round_ends=[{"round": 4, "winner": "CT"}])
    hl = detect_highlights(demo, "p1")
    assert len(hl) == 1
    assert "1v2" in hl[0]["tags"]


def test_weapon_filter():
    assert classify_weapon("awp") == "awp"
    assert classify_weapon("deagle") == "deagle"
    assert classify_weapon("ak47") == "rifles"
    kills = [
        _kill(1000, 1, victim="v1", weapon="awp"),
        _kill(1100, 1, victim="v2", weapon="awp"),
        _kill(4000, 2, victim="v3", weapon="deagle"),
        _kill(4100, 2, victim="v4", weapon="deagle"),
    ]
    demo = _make_demo(kills)
    assert len(detect_highlights(demo, "76561198000000001", weapon_filter="awp")) == 1
    assert len(detect_highlights(demo, "76561198000000001", weapon_filter="pistols")) == 1
    assert len(detect_highlights(demo, "76561198000000001", weapon_filter="rifles")) == 0


def test_merge_tick_segments_splits_long_pauses():
    segs = merge_tick_segments([1000, 1200, 5000], tick_rate=64.0, max_gap_sec=8.0)
    assert len(segs) == 2
    assert segs[0]["start_tick"] < 1000
    assert segs[1]["start_tick"] > 4000


def test_merge_round_highlights_combines_duplicate_clutches():
    clips = [
        {
            "round": 5,
            "label": "1v2",
            "start_tick": 10000,
            "end_tick": 10500,
            "kills": 1,
            "kill_ticks": [10200],
            "tags": ["1v2"],
            "weapons": ["ak47"],
            "spectacle_score": 50,
        },
        {
            "round": 5,
            "label": "1v3",
            "start_tick": 10400,
            "end_tick": 11000,
            "kills": 2,
            "kill_ticks": [10700],
            "tags": ["1v3"],
            "weapons": ["deagle"],
            "spectacle_score": 70,
        },
    ]
    merged = merge_round_highlights(clips, tick_rate=64.0, max_gap_sec=12.0)
    assert len(merged) == 1
    assert merged[0]["label"] == "1v3"
    assert merged[0]["start_tick"] == 10000
    assert merged[0]["end_tick"] == 11000
    assert merged[0]["kill_ticks"] == [10200, 10700]
