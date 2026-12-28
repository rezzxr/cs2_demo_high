"""Tests for CS2 .cfg and .vdm generation."""

from app.cs2_recorder import build_steam_launch_uri, generate_cs2_cfg, generate_vdm


SAMPLE_CLIPS = [
    {"round": 3, "label": "4K", "primary_weapon": "ak47", "start_tick": 12000, "end_tick": 12800},
    {"round": 7, "label": "ACE", "primary_weapon": "awp", "start_tick": 32000, "end_tick": 33000},
]


def test_generate_cs2_cfg_contains_binds_and_ticks():
    cfg = generate_cs2_cfg("match.dem", SAMPLE_CLIPS, player_name="s1mple")
    assert "demo_gototick 12000" in cfg
    assert "demo_gototick 32000" in cfg
    assert 'bind "F1" "hl_clip_1"' in cfg
    assert 'bind "F2" "hl_clip_2"' in cfg
    assert "s1mple" in cfg


def test_generate_vdm_contains_demoactions():
    vdm = generate_vdm("match.dem", SAMPLE_CLIPS)
    assert "demoactions" in vdm
    assert 'starttick "12000"' in vdm
    assert 'starttick "12800"' in vdm
    assert "demo_gototick 32000" in vdm
    assert "demo_pause 1" in vdm


def test_build_steam_launch_uri_encodes_spaces():
    uri = build_steam_launch_uri(width=1280, height=960, cfg_name="clipper_auto.cfg")
    assert uri == (
        "steam://rungameid/730//"
        "-windowed%20-noborder%20-w%201280%20-h%20960%20+exec%20clipper_auto.cfg"
    )
