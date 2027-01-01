"""Which buttons the AI's moves press in a game, and reading them from the game's own files. SYNTHETIC files."""

import json
import struct
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_pad  # noqa: E402
import ai_player  # noqa: E402
import game_catalog  # noqa: E402
import pad_turn_kit  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402
from aether.control.governor import Governor  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402
from aether.control.motor import MotorModel  # noqa: E402
from aether.control.policy import GovernorConfig  # noqa: E402
from aether.control.safety import KillSwitch  # noqa: E402

PROFILE = {"id": "g", "title": "Synthetic game", "shelf": "Local", "launch": "local", "executable": "g/run.exe",
           "window_title": "Synthetic"}  # fmt: skip
WRAPPER = """[general]
onelayout = TRUE
[pad_a]
guid = 0CE6054C-0000-0000-0000-504944564944
pad_button0 = pad_button1
pad_button1 = pad_button3
pad_button2 = pad_button2
pad_button3 = pad_button0
"""
CONFIG = bytes(30) + struct.pack("<14I", 0, 1, 2, 3, 4, 5, 6, 7, 8, 54, 50, 48, 52, 9) + bytes(40)


def card(tmp_path, **section):
    profiles = tmp_path / "profiles"
    profiles.mkdir(exist_ok=True)
    (profiles / "installed-game-profiles.json").write_text(json.dumps([{**PROFILE, **section}]), encoding="utf-8")
    return game_catalog.local_catalog(profiles, home=tmp_path, program_data=tmp_path, packs_dir=tmp_path)[0]


def test_a_game_without_the_section_keeps_the_pad_it_had(tmp_path):
    assert ai_pad.of(None) == ai_pad.of(card(tmp_path)) == ai_pad.AiPad((), False)


def test_a_profile_picks_the_buttons(tmp_path):
    pad = card(tmp_path, ai_pad={"one_controller": True, "buttons": {"confirm": "WEST"}}).ai_pad
    assert pad == ai_pad.AiPad((("confirm", "WEST"),), True)


@pytest.mark.parametrize(
    "section",
    [[], {"kind": "x360"}, {"button": {}}, {"buttons": {"confirm": "A"}}, {"one_controller": 1},
     {"buttons": {"forward": "WEST"}}, {"buttons": {"confirm": ["WEST"]}}],
)  # fmt: skip
def test_a_wrong_section_is_said_on_the_card(tmp_path, section):
    wrong = card(tmp_path, ai_pad=section)
    assert not wrong.installed and "ai_pad" in wrong.problem


# The MSI's own mgs.cfg, read on 2027-01-01: confirm is button 0, crouch and cancel are button 2, first person is 3.
# Directions are 54, 50, 48, 52, the POV hat, not the stick.
LIVE = bytes(30) + struct.pack("<14I", 3, 5, 0, 2, 4, 6, 1, 7, 12, 54, 50, 48, 52, 8) + bytes(40)


def test_the_shipped_profile_matches_the_live_config_and_keeps_crouch_off_first_person():
    shipped = json.loads((Path(game_catalog.__file__).parent / "installed-game-profiles.json").read_text("utf-8"))
    pads = [ai_pad.from_profile(profile["ai_pad"]) for profile in shipped if "ai_pad" in profile]
    live = ai_pad.game_buttons(LIVE)
    assert [dict(pad.buttons) for pad in pads] == [ai_pad.ai_buttons(live)]
    assert ai_pad.ai_buttons(live) == {"confirm": "SOUTH", "cancel": "WEST", "crouch": "WEST"}
    assert live["first person view"] == 3
    assert ai_pad.walks_on_the_hat(live)


def test_the_moves_press_the_games_own_buttons(tmp_path):
    def pressed(move):
        out, log = DryRunAdapter(), IntentLog(tmp_path / f"{move}.jsonl")
        gov = Governor(GovernorConfig(), MotorModel(seed=1), out, log, KillSwitch(), lambda: True)
        player = ai_player.AIPlayer(gov, lambda: None, None)
        player.buttons = {"confirm": "WEST"}
        player.start()
        player.send(move)
        end = time.monotonic() + 0.4  # the motor waits a moment before a press, as a hand does
        while time.monotonic() < end:
            gov.tick()
            time.sleep(0.004)
        player.stop()
        return set().union(*(frame.buttons for frame in out.frames))

    assert pressed("confirm") == {"WEST"}
    assert pressed("menu_down") == {"DPAD_DOWN"}
    assert ai_player.MOVES["confirm"][0]["buttons"] == {"SOUTH"}  # other games keep it
    assert ai_player.MOVES["crouch"][0]["buttons"] == {"SOUTH"}  # other games keep it


def test_the_shipped_profile_keeps_confirm_and_crouch_off_first_person_view(tmp_path):
    """The live config: confirm is SOUTH, crouch and cancel are WEST, first person is NORTH."""
    shipped = json.loads((Path(game_catalog.__file__).parent / "installed-game-profiles.json").read_text("utf-8"))
    buttons = dict(ai_pad.from_profile(next(p["ai_pad"] for p in shipped if p.get("id") == "mgs")).buttons)
    assert buttons == {"confirm": "SOUTH", "cancel": "WEST", "crouch": "WEST"}
    assert "NORTH" not in buttons.values()

    def pressed(move):
        out, log = DryRunAdapter(), IntentLog(tmp_path / f"{move}.jsonl")
        gov = Governor(GovernorConfig(), MotorModel(seed=1), out, log, KillSwitch(), lambda: True)
        player = ai_player.AIPlayer(gov, lambda: None, None)
        player.buttons = buttons
        player.start()
        player.send(move)
        end = time.monotonic() + 0.4  # the motor waits a moment before a press, as a hand does
        while time.monotonic() < end:
            gov.tick()
            time.sleep(0.004)
        player.stop()
        return set().union(*(frame.buttons for frame in out.frames))

    assert pressed("confirm") == {"SOUTH"}
    assert pressed("crouch") == {"WEST"}
    assert pressed("cancel") == {"WEST"}


# -- reading the game's files ------------------------------------------------------------------------------------------


def test_the_ai_and_the_player_confirm_with_different_buttons():
    """The wrapper keeps the DualSense's own labels; the AI's frame reaches the game in the Xbox order."""
    actions, section = ai_pad.game_buttons(CONFIG), ai_pad.wrapper_sections(WRAPPER)[ai_pad.DUALSENSE_ID]
    assert [ai_pad.players_button(section, n) for n in range(4)] == ["triangle", "square", "circle", "cross"]
    assert ai_pad.players_button(section, actions["pause menu"]) == "options"
    assert ai_pad.ai_buttons(actions) == {"confirm": "WEST", "cancel": "NORTH", "crouch": "NORTH"}


@pytest.mark.parametrize("data", [b"", CONFIG[:50], bytes(30) + b"\xff" * 80])
def test_an_unexpected_config_is_not_guessed_at(data):
    assert ai_pad.game_buttons(data) is None


def test_the_check_reads_the_files_and_writes_nothing(tmp_path, capsys):
    (tmp_path / "dixi.ini").write_text(WRAPPER, encoding="utf-8")
    (tmp_path / "mgs.cfg").write_bytes(CONFIG)
    before = {path: path.stat().st_mtime_ns for path in tmp_path.iterdir()}
    assert pad_turn_kit.read_files(tmp_path) == {"confirm": "WEST", "cancel": "NORTH", "crouch": "NORTH"}
    assert "on your DualSense: confirm = circle, cancel = cross" in capsys.readouterr().out
    assert {path: path.stat().st_mtime_ns for path in tmp_path.iterdir()} == before
    assert pad_turn_kit.read_files(tmp_path / "nothing") == {}


def test_the_live_config_is_read_from_the_game_folder(tmp_path):
    (tmp_path / "mgs.cfg").write_bytes(LIVE)
    assert ai_pad.read_game(tmp_path) == ({"confirm": "SOUTH", "cancel": "WEST", "crouch": "WEST"}, True)
    assert ai_pad.read_game(tmp_path / "missing") == ({}, False)
