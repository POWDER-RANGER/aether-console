"""SYNTHETIC tests for the read-only telemetry decoder. No game or process: hand-made byte blocks only.
Passing says the decoder validates and refuses bad input; it says nothing about the live game."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import memtap  # noqa: E402
import telemetry as tl  # noqa: E402

PROFILE = ROOT / "game-packs" / "mgs1" / "telemetry-profile.json"
HASH = "795f92c157d820fca62740f2144b45dd14a77d480585b60e3fec53475064f23e"


def _profile():
    return tl.load_profile(PROFILE, exe_hash=HASH)


def _reader(**vals):
    return memtap.BytesReader(tl.pack_synthetic(_profile(), **vals))


def test_profile_refuses_other_executable():
    with pytest.raises(ValueError, match="different executable"):
        tl.load_profile(PROFILE, exe_hash="0" * 64)


def test_profile_needs_a_hash():
    with pytest.raises(ValueError, match="exe_path or exe_hash"):
        tl.load_profile(PROFILE)


def test_decodes_state():
    t = tl.Telemetry(
        _reader(stage="s00a", pos_x=-4201, pos_y=1104, pos_z=-1646, life=256, max_life=256, alert=3), _profile()
    )
    s = t.read()
    assert (s.stage, s.x, s.z, s.life, s.alert) == ("s00a", -4201, -1646, 256, 3)
    assert s.pos() == (-4201, -1646) and s.hunted and s.alert_name == "alert"


def test_bad_values_become_none_not_guesses():
    t = tl.Telemetry(_reader(stage="zz!!", pos_x=5, pos_y=0, pos_z=6, life=256, max_life=256, alert=9), _profile())
    s = t.read()
    assert s.stage is None and s.alert is None  # junk stage name and out-of-range alert are refused
    assert s.pos() == (5, 6)
    assert t.bad["stage"] == 1 and t.bad["alert"] == 1


def test_unreadable_memory_gives_no_state():
    assert tl.Telemetry(memtap.BytesReader({}), _profile()).read() is None


def test_profile_json_is_wellformed_and_labelled():
    p = json.loads(PROFILE.read_text(encoding="utf-8"))
    assert p["schema"] == tl.SCHEMA and "PARTIALLY VERIFIED" in p["evidence"]
    assert set(p["fields"]) >= {"stage", "pos_x", "pos_z", "life", "alert"}


# ---------------------------------------------------------------- fuse (SYNTHETIC)

import agent_core as ac  # noqa: E402
import telemetry_fuse as tf  # noqa: E402


def _ws(scene="play", motion=0.3):
    return ac.WorldState(scene, motion, False, frozenset())


def _gs(alert=0, pos=(0, 0), stage="s00a"):
    return tl.GameState(0.0, stage=stage, x=pos[0], z=pos[1], alert=alert)


def test_game_alert_overrides_screen():
    s, note = tf.fuse(_ws("play"), _gs(alert=3))
    assert s.scene == "alert" and "game says alert" in note
    s, _ = tf.fuse(_ws("play"), _gs(alert=2))
    assert s.scene == "evasion"


def test_game_clear_overrides_false_alert_but_not_cutscene():
    assert tf.fuse(_ws("alert"), _gs(alert=0))[0].scene == "play"
    assert tf.fuse(_ws("codec"), _gs(alert=3))[0].scene == "codec"  # the screen owns cutscenes and Codec


def test_missing_reading_changes_nothing():
    s = _ws("alert")
    assert tf.fuse(s, None) == (s, None)


def test_position_decides_moved_not_pixels():
    prev = _gs(pos=(0, 0))
    still = tf.fuse(_ws(motion=0.5), _gs(pos=(5, 5)), prev)[0]  # busy picture, Snake did not move
    assert still.motion == 0.0
    walked = tf.fuse(_ws(motion=0.0), _gs(pos=(400, 0)), prev)[0]
    assert walked.motion >= ac.MOVE_MOTION


def test_teleport_and_stage_change_keep_pixel_verdict():
    prev = _gs(pos=(0, 0))
    assert tf.fuse(_ws(motion=0.2), _gs(pos=(9000, 0)), prev)[0].motion == 0.2
    assert tf.fuse(_ws(motion=0.2), _gs(pos=(0, 0), stage="s01a"), prev)[0].motion == 0.2
