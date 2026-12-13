"""Per-game input profiles and the switchable output. SYNTHETIC frames, recording backends; no Windows input."""

import json
from pathlib import Path

import pytest

from aether.control.adapters import DryRunAdapter, OutputAdapter, SwitchableOutput
from aether.control.input_profile import load_input_profile
from aether.control.intent import GamepadFrame
from aether.control.kbm import KbmPlanner, KeyboardMouseAdapter, RecordingBackend

ROOT = Path(__file__).resolve().parents[2]
MGS1 = ROOT / "game-packs" / "mgs1" / "input-profile.json"
BACKSLASH, SHIFT, ENTER, RIGHT_ARROW = 0xDC, 0x10, 0x0D, 0x27


def write(tmp_path, data):
    path = tmp_path / "input-profile.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


GOOD = {
    "schema": "aether.input_profile.v1",
    "game": "synthetic",
    "adapter": "kbm",
    "keyboard": {"DPAD_RIGHT": {"key": "D", "label": "VERIFIED_MSI"}, "SOUTH": {"key": "SPACE", "label": "HEARD"}},
}


def test_shipped_mgs1_profile_sends_backslash_for_right_and_never_the_right_arrow():
    profile = load_input_profile(MGS1)
    assert profile.adapter == "kbm" and profile.game == "mgs1-gog-2000"
    plan = KbmPlanner(profile.kbm_mapping())
    assert plan.plan(GamepadFrame(buttons=frozenset({"DPAD_RIGHT"})), 0.02).keys == {BACKSLASH}
    assert plan.plan(GamepadFrame(lx=1.0), 0.02).keys == {BACKSLASH}
    assert plan.plan(GamepadFrame(buttons=frozenset({"SOUTH", "START"})), 0.02).keys == {SHIFT, ENTER}
    every = GamepadFrame(lx=1, ly=1, buttons=frozenset({"DPAD_RIGHT", "DPAD_UP", "SOUTH", "EAST", "START"}))
    assert RIGHT_ARROW not in plan.plan(every, 0.02).keys
    assert profile.tested() == 10
    assert set(profile.unmapped_buttons()) == {
        "WEST", "NORTH", "LEFT_SHOULDER", "RIGHT_SHOULDER", "LEFT_THUMB", "RIGHT_THUMB", "BACK",
    }  # fmt: skip


def test_profile_keyboard_adapter_releases_on_focus_loss():
    profile = load_input_profile(MGS1)
    backend, front = RecordingBackend(), [True]
    out = KeyboardMouseAdapter(profile.kbm_mapping(), backend=backend, focus=lambda: front[0])
    out.apply(GamepadFrame(buttons=frozenset({"DPAD_RIGHT"})))
    front[0] = False
    out.apply(GamepadFrame(buttons=frozenset({"DPAD_RIGHT"})))
    assert backend.events == [("key", BACKSLASH, True), ("key", BACKSLASH, False)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"schema": "other"}, "schema"),
        ({"game": ""}, "game"),
        ({"adapter": "mouse"}, "adapter"),
        ({"threshold": "high"}, "threshold"),
        ({"keyboard": []}, "keyboard"),
        ({"keyboard": {}}, "at least one"),
        ({"keyboard": {"SOUTH": "SPACE"}}, "'key'"),
        ({"keyboard": {"SOUTH": {"key": "SPACE", "label": "GUESS"}}}, "label"),
        ({"keyboard": {"JUMP": {"key": "SPACE", "label": "HEARD"}}}, "unknown control target"),
        ({"keyboard": {"SOUTH": {"key": "NOPE", "label": "HEARD"}}}, "unknown key"),
    ],
)
def test_bad_profiles_are_refused(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        load_input_profile(write(tmp_path, {**GOOD, **change}))


def test_pad_profile_needs_no_keys(tmp_path):
    profile = load_input_profile(write(tmp_path, {**GOOD, "adapter": "x360", "keyboard": {}}))
    assert profile.adapter == "x360" and profile.bindings == ()


class Recorder(OutputAdapter):
    def __init__(self, name, events):
        self.name, self.events = name, events

    def apply(self, frame):
        self.events.append((self.name, "apply", frozenset(frame.buttons)))

    def close(self):
        self.events.append((self.name, "close", None))


def test_switch_neutralises_and_closes_the_old_output_before_the_new_one_takes_frames():
    events = []
    out = SwitchableOutput(Recorder("pad", events))
    out.apply(GamepadFrame(buttons=frozenset({"SOUTH"})))
    previous = out.use(Recorder("keys", events))
    out.apply(GamepadFrame(buttons=frozenset({"EAST"})))
    assert previous.name == "pad" and out.name == "keys"
    assert events == [
        ("pad", "apply", frozenset({"SOUTH"})),
        ("pad", "apply", frozenset()),
        ("pad", "close", None),
        ("keys", "apply", frozenset()),
        ("keys", "apply", frozenset({"EAST"})),
    ]


def test_switch_still_moves_on_when_the_old_output_fails():
    class Broken(OutputAdapter):
        name = "broken"

        def apply(self, frame):
            raise OSError("device gone")

    out = SwitchableOutput(Broken())
    new = DryRunAdapter()
    with pytest.raises(OSError):
        out.use(new)
    assert out.current is new and new.frames == [GamepadFrame.neutral()]
