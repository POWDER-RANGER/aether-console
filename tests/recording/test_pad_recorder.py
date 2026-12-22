"""SYNTHETIC: pad recorder mapping (physical pad -> agent action names -> game keys) and frame sync."""

import json

import pytest

from aether.control.input_profile import load_input_profile
from aether.control.intent import GamepadFrame
from aether.control.player import KeyboardSource
from aether.recording.pad_recorder import (
    ActionMapper,
    InputRecorder,
    keyboard_mapping,
    sdl_state_to_frame,
    sync,
    video_frame_times,
    write_dataset,
    write_meta,
)

PROFILE = load_input_profile("game-packs/mgs1/input-profile.json")


def test_dualsense_cross_is_south_and_crouches():
    f = sdl_state_to_frame({"a": True}, {})
    assert f.buttons == {"SOUTH"}
    assert ActionMapper(PROFILE).map(f).keys == ("SHIFT",)


def test_dualsense_buttons_follow_position_not_symbol():
    f = sdl_state_to_frame({"b": True, "x": True, "y": True, "start": True}, {})
    assert f.buttons == {"EAST", "WEST", "NORTH", "START"}


def test_sdl_y_axis_is_flipped_to_up_positive():
    up = sdl_state_to_frame({}, {"lefty": -32768})
    assert up.ly == pytest.approx(1.0)
    m = ActionMapper(PROFILE).map(up)
    assert m.actions == ("LY+",) and m.keys == ("UP",)


def test_stick_inside_deadzone_is_neutral():
    f = sdl_state_to_frame({}, {"leftx": 5000, "lefty": -5000, "lefttrigger": 20})
    assert f == GamepadFrame.neutral()


def test_right_on_this_build_is_backslash():
    m = ActionMapper(PROFILE).map(sdl_state_to_frame({"dpright": True}, {}))
    assert m.actions == ("DPAD_RIGHT",) and m.keys == ("BACKSLASH",)
    m = ActionMapper(PROFILE).map(sdl_state_to_frame({}, {"leftx": 32767}))
    assert m.actions == ("LX+",) and m.keys == ("BACKSLASH",)


def test_stick_below_profile_threshold_is_not_a_key():
    f = GamepadFrame(lx=0.4)
    assert ActionMapper(PROFILE).map(f).actions == ()


def test_unbound_buttons_are_reported_not_dropped():
    m = ActionMapper(PROFILE).map(sdl_state_to_frame({"x": True, "a": True}, {}))
    assert m.actions == ("SOUTH", "WEST")
    assert m.keys == ("SHIFT",)
    assert m.unmapped == ("WEST",)


def test_triggers_and_diagonal_together():
    f = sdl_state_to_frame({}, {"leftx": -32768, "lefty": 32767, "righttrigger": 32767})
    m = ActionMapper(PROFILE).map(f)
    assert m.actions == ("LX-", "LY-", "RT")
    assert m.keys == ("DOWN", "LEFT")
    assert m.unmapped == ("RT",)


def test_keyboard_play_records_the_dpad_not_the_stick():
    km = keyboard_mapping(PROFILE)
    assert km["UP"] == "DPAD_UP" and km["BACKSLASH"] == "DPAD_RIGHT" and km["SHIFT"] == "SOUTH"
    down = {0x26, 0x10}  # VK_UP, VK_SHIFT
    src = KeyboardSource(km, key_state=lambda vk: vk in down)
    m = ActionMapper(PROFILE).map(src.read())
    assert m.actions == ("DPAD_UP", "SOUTH") and m.keys == ("SHIFT", "UP")


class Seq:
    def __init__(self, frames):
        self.frames = list(frames)
        self.name = "seq"

    def read(self):
        return self.frames.pop(0)


def test_recorder_writes_changes_and_heartbeats(tmp_path):
    clock = iter([0, 10, 20, 1_500_000_000, 1_600_000_000, 1_700_000_000])
    held = sdl_state_to_frame({"a": True}, {})
    src = Seq([GamepadFrame.neutral(), held, held, held, None, GamepadFrame.neutral()])
    rec = InputRecorder(src, ActionMapper(PROFILE), tmp_path / "inputs.jsonl", clock=lambda: next(clock))
    for _ in range(6):
        rec.poll()
    rec.close()
    lines = [json.loads(x) for x in (tmp_path / "inputs.jsonl").read_text().splitlines()]
    assert [x["t_ns"] for x in lines] == [0, 10, 1_500_000_000, 1_600_000_000, 1_700_000_000]
    assert lines[1]["actions"] == ["SOUTH"] and lines[1]["keys"] == ["SHIFT"]
    assert lines[3] == {"t_ns": 1_600_000_000, "connected": False}


def _inputs():
    return [
        {"t_ns": 100, "connected": True, "frame": {"buttons": []}, "actions": [], "keys": []},
        {"t_ns": 250, "connected": True, "frame": {"buttons": ["SOUTH"]}, "actions": ["SOUTH"], "keys": ["SHIFT"]},
        {"t_ns": 400, "connected": False},
    ]


def test_sync_pairs_each_frame_with_the_input_held_at_capture():
    frames = [{"idx": i, "t_ns": t, "path": f"f{i}.jpg"} for i, t in enumerate([50, 100, 249, 250, 399, 450])]
    rows = list(sync(_inputs(), frames))
    assert [r["actions"] for r in rows] == [[], [], [], ["SOUTH"], ["SOUTH"], []]
    assert rows[0]["action"] is None and rows[5]["action"] is None
    assert rows[3]["input_t_ns"] == 250 and rows[3]["path"] == "f3.jpg"


def test_sync_latency_moves_inputs_earlier():
    frames = [{"idx": 0, "t_ns": 300}]
    assert list(sync(_inputs(), frames))[0]["actions"] == ["SOUTH"]
    assert list(sync(_inputs(), frames, latency_ns=100))[0]["actions"] == []


def test_obs_video_frames_land_on_the_recorder_clock():
    meta = {"t_ns": 1_000_000_000, "wall": 1000.0}
    out = video_frame_times(3, 30.0, 1000.5, meta)
    assert [f["t_ns"] for f in out] == [1_500_000_000, 1_533_333_333, 1_566_666_667]
    with pytest.raises(ValueError):
        video_frame_times(1, 0, 0, meta)


def test_write_dataset_end_to_end(tmp_path):
    meta = write_meta(tmp_path, game="mgs1-gog-2000")
    assert json.loads((tmp_path / "meta.json").read_text())["schema"] == "aether.pad_recording.v1"
    (tmp_path / "inputs.jsonl").write_text("\n".join(json.dumps(x) for x in _inputs()) + "\n")
    (tmp_path / "frames.jsonl").write_text(
        "\n".join(json.dumps({"idx": i, "t_ns": t}) for i, t in [(0, 120), (1, 260)])
    )
    assert write_dataset(tmp_path) == 2
    rows = [json.loads(x) for x in (tmp_path / "dataset.jsonl").read_text().splitlines()]
    assert rows[1]["keys"] == ["SHIFT"]
    assert meta["t_ns"] > 0


def test_record_inputs_sync_command(tmp_path, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("record_inputs", "scripts/record_inputs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    write_meta(tmp_path, game="mgs1-gog-2000")
    (tmp_path / "inputs.jsonl").write_text("\n".join(json.dumps(x) for x in _inputs()) + "\n")
    (tmp_path / "frames.jsonl").write_text(json.dumps({"idx": 0, "t_ns": 300}) + "\n")
    assert mod.main(["sync", str(tmp_path)]) == 0
    assert "1 frames, 1 with an input held" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        mod.main(["sync", str(tmp_path), "--obs-video", "x.mkv"])
