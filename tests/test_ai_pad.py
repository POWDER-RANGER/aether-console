"""Which virtual pad the AI has in a game, what it presses there, and the live check. SYNTHETIC files and pictures."""

import json
import struct
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_pad  # noqa: E402
import ai_player  # noqa: E402
import check_ai_pad  # noqa: E402
import game_catalog  # noqa: E402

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
guid = 05C4054C-0000-0000-0000-504944564944
pad_button0 = pad_button2
pad_button1 = pad_button0
pad_button2 = pad_button1
pad_button8 = pad_button12
pad_button9 = pad_button8
pad_button12 = pad_button9
[pad_b]
guid = 028E045E-0000-0000-0000-504944564944
pad_zaxisplus = pad_button6
pad_button6 = pad_button8
pad_button7 = pad_button9
"""
CONFIG = bytes(30) + struct.pack("<14I", 0, 1, 2, 3, 4, 5, 6, 7, 8, 54, 50, 48, 52, 9) + bytes(40)


def card(tmp_path, **section):
    profiles = tmp_path / "profiles"
    profiles.mkdir(exist_ok=True)
    (profiles / "installed-game-profiles.json").write_text(json.dumps([{**PROFILE, **section}]), encoding="utf-8")
    return game_catalog.local_catalog(profiles, home=tmp_path, program_data=tmp_path, packs_dir=tmp_path)[0]


def test_a_game_without_the_section_keeps_the_pad_it_had(tmp_path):
    assert ai_pad.of(None) == ai_pad.of(card(tmp_path)) == ai_pad.AiPad("x360", (), False)


def test_a_profile_picks_the_pad_and_its_buttons(tmp_path):
    pad = card(tmp_path, ai_pad={"kind": "ds4", "one_controller": True, "buttons": {"confirm": "WEST"}}).ai_pad
    assert pad == ai_pad.AiPad("ds4", (("confirm", "WEST"),), True)


@pytest.mark.parametrize(
    "section",
    [[], {"kind": "wheel"}, {"kind": ["x360"]}, {"button": {}}, {"buttons": {"confirm": "A"}}, {"one_controller": 1},
     {"buttons": {"forward": "WEST"}}, {"buttons": {"confirm": ["WEST"]}}],
)  # fmt: skip
def test_a_wrong_section_is_said_on_the_card(tmp_path, section):
    wrong = card(tmp_path, ai_pad=section)
    assert not wrong.installed and "ai_pad" in wrong.problem


def test_the_shipped_profile_does_not_press_first_person_view_for_confirm():
    shipped = json.loads((Path(game_catalog.__file__).parent / "installed-game-profiles.json").read_text("utf-8"))
    pads = [ai_pad.from_profile(profile["ai_pad"]) for profile in shipped if "ai_pad" in profile]
    default_layout = ai_pad.buttons_for_moves(
        ai_pad.game_buttons(CONFIG), ai_pad.pad_buttons("x360", ai_pad.wrapper_sections(WRAPPER)["028E045E"])
    )
    assert [dict(pad.buttons) for pad in pads] == [default_layout]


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


# -- reading the game's files ------------------------------------------------------------------------------------------


def test_both_pads_give_the_same_face_buttons_and_differ_on_start():
    """Why the pad stays an Xbox 360 one: as a DS4, Start would arrive as the codec button."""
    sections, actions = ai_pad.wrapper_sections(WRAPPER), ai_pad.game_buttons(CONFIG)
    x360, ds4 = (ai_pad.pad_buttons(kind, sections[ai_pad.IDS[kind]]) for kind in ai_pad.KINDS)
    assert [x360[n] for n in range(4)] == [ds4[n] for n in range(4)] == ["SOUTH", "EAST", "WEST", "NORTH"]
    assert (x360[actions["pause menu"]], ds4[actions["pause menu"]]) == ("START", "GUIDE")
    assert (x360[actions["codec"]], ds4[actions["codec"]]) == ("BACK", "START")


@pytest.mark.parametrize("data", [b"", CONFIG[:50], bytes(30) + b"\xff" * 80])
def test_an_unexpected_config_is_not_guessed_at(data):
    assert ai_pad.game_buttons(data) is None


def test_the_check_reads_and_prints_and_writes_nothing(tmp_path, capsys):
    (tmp_path / "dixi.ini").write_text(WRAPPER, encoding="utf-8")
    (tmp_path / "mgs.cfg").write_bytes(CONFIG)
    before = {path: path.stat().st_mtime_ns for path in tmp_path.iterdir()}
    wanted = check_ai_pad.read_files(tmp_path)
    assert wanted["x360"] == {"confirm": "WEST", "cancel": "NORTH", "crouch": "NORTH"}
    assert "x360 (028E045E): listed, line 11" in capsys.readouterr().out
    assert {path: path.stat().st_mtime_ns for path in tmp_path.iterdir()} == before
    assert check_ai_pad.read_files(tmp_path / "nothing") == {}


# -- trying the menu ---------------------------------------------------------------------------------------------------


class Menu:
    """A still picture that moves when the game takes a button."""

    def __init__(self, takes, front=True):
        self.takes, self.front, self.row, self.presses = takes, front, 0, []

    def press(self, button):
        self.presses.append(button)
        self.row += button in self.takes

    def picture(self):
        return Image.new("L", (320, 180), 40 * (self.row % 5))

    def run(self, **kw):
        return check_ai_pad.try_menu(self.press, self.picture, lambda: self.front, say=lambda _: None,
                                     sleep=lambda _: None, **kw)  # fmt: skip


def test_the_first_button_that_confirms_ends_the_check():
    menu = Menu({"DPAD_DOWN", "DPAD_UP", "EAST"})
    assert menu.run() == {"DPAD_DOWN": True, "DPAD_UP": True, "confirm": "EAST"}
    assert menu.presses == ["DPAD_DOWN", "DPAD_UP", "WEST", "EAST"]


def test_a_game_that_ignores_the_pad_is_told_apart_from_a_wrong_button():
    assert Menu(set()).run() == {"DPAD_DOWN": False, "DPAD_UP": False, "confirm": None}
    assert Menu({"DPAD_DOWN"}).run()["DPAD_DOWN"] is True


def test_nothing_is_pressed_while_the_game_is_not_in_front():
    menu = Menu({"WEST"}, front=False)
    assert menu.run() == {"DPAD_DOWN": None, "DPAD_UP": None, "confirm": None} and menu.presses == []


def test_the_games_own_files_choose_what_is_tried_first():
    assert check_ai_pad.candidates({"confirm": "EAST"})[:2] == ("EAST", "WEST")
    assert check_ai_pad.candidates({}) == check_ai_pad.CONFIRMS


def test_the_checks_presses_go_through_the_governor(tmp_path):
    out, front = DryRunAdapter(), [True]
    gov = Governor(GovernorConfig(), MotorModel(seed=1), out, IntentLog(tmp_path / "s.jsonl"), KillSwitch(),
                   lambda: front[0])  # fmt: skip
    check_ai_pad.make_press(gov)("WEST")
    assert {"WEST"} in [frame.buttons for frame in out.frames] and not out.frames[-1].buttons
    assert gov.stats["proposed"] == gov.stats["allowed"] == 1
