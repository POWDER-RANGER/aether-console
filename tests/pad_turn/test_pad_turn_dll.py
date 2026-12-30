"""The dinput.dll that lets one controller slot change hands, driven through a stand-in game.

It runs on Windows as it is and on Linux through Wine. The programs come from game-packs/mgs1/pad-turn/build.sh; without
the 32-bit compiler (or PAD_TURN_BUILD, a folder with them already built) these tests are skipped.
"""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from aether.control.intent import GamepadFrame
from aether.control.pad_turn import PadTurn

KIT = Path(__file__).parents[2] / "game-packs/mgs1/pad-turn"
DS5, X360, DS4 = "0CE6054C", "028E045E", "05C4054C"
WINDOWS = sys.platform == "win32"
REST = "x=32767 y=32767 rx=32767 ry=32767 rz=0 pov=-1"
STALE = 0.35
GAP = 0.08  # the 40 ms between two turns, and the 16 ms steps of the Windows clock
CROSS, CIRCLE = 1, 2  # bits of the stand-in's own controller


@pytest.fixture(scope="session")
def programs(tmp_path_factory):
    ready = os.environ.get("PAD_TURN_BUILD")
    if ready:
        return Path(ready)
    if not shutil.which("i686-w64-mingw32-gcc") or not (WINDOWS or shutil.which("wine")):
        pytest.skip("needs the 32-bit MinGW compiler, and Wine outside Windows")
    out = tmp_path_factory.mktemp("pad-turn")
    subprocess.run(["sh", str(KIT / "build.sh"), str(out)], check=True)
    return out


class Memory:
    """The shared block seen through the stand-in, because Python outside Wine has no Windows shared memory."""

    def __init__(self, game):
        self.game = game

    def __getitem__(self, at):
        return bytes.fromhex(self.game(f"peek {at.start} {at.stop}"))

    def __setitem__(self, at, data):
        self.game(f"poke {at.start} {data.hex()}")


class Game:
    def __init__(self, folder, pads, with_dll=True, next_dll=True):
        names = ["fake_game.exe"] + ["dinput.dll"] * with_dll + ["dinput_next.dll"] * next_dll
        for name in names:
            shutil.copy(self.source / name, folder)
        if not with_dll:  # what the game did before: its own DirectInput, alone
            shutil.copy(self.source / "dinput_next.dll", folder / "dinput.dll")
        kept = os.environ if WINDOWS else ("HOME", "PATH", "DISPLAY", "WINEPREFIX")  # Wine 9 crashes on a large one
        env = {name: os.environ[name] for name in kept if name in os.environ}
        env |= {"FAKE_PADS": pads, "WINEDEBUG": "-all", "WINEDLLOVERRIDES": "dinput=n,b"}
        self.process = subprocess.Popen(
            ([] if WINDOWS else ["wine"]) + [str(folder / "fake_game.exe")],
            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )  # fmt: skip
        self.folder = folder
        self.pid = int(self("pid"))
        self.console_starts()

    def console_starts(self):
        self.turn = PadTurn() if WINDOWS else PadTurn(Memory(self), lambda: int(self("tick")))

    def console_closes(self):
        self.turn.view.close() if WINDOWS else self("forget")

    def __call__(self, line):
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        answer = self.process.stdout.readline().strip()
        assert answer and not answer.startswith("?"), f"{line!r}: {answer!r}, exit {self.process.poll()}"
        return answer

    def ai(self, *buttons, **sticks):
        self.turn.ai(GamepadFrame(buttons=frozenset(buttons), **sticks), self.pid)

    def ai_reads(self, *buttons, **sticks):
        """What the game reads on the AI's turn, once the moment between two turns is over."""
        self.ai(*buttons, **sticks)
        self("read")
        time.sleep(GAP)
        self.ai(*buttons, **sticks)
        return self("read")

    def player_reads(self):
        self("read")
        time.sleep(GAP)
        return self("read")

    def hold(self, buttons=0, x=32767, y=32767, pov=-1, pad=0):
        self(f"set {pad} {x} {y} {pov} {buttons:x}")


@pytest.fixture
def play(programs, tmp_path):
    games = []

    def start(pads=f"{DS5},{DS5},{X360}", how="plain", expect=DS5, **options):
        Game.source = programs
        folder = tmp_path / str(len(games))
        folder.mkdir()
        games.append(Game(folder, pads, **options))
        assert games[-1](f"start {how}") == expect
        return games[-1]

    yield start
    for game in games:
        game.process.stdin.close()
        try:
            game.process.wait(20)
        except subprocess.TimeoutExpired:
            game.process.kill()


def test_without_the_dll_the_game_never_hears_the_ai(play):
    """The fault this repairs, so that the tests below are known to catch it."""
    game = play(with_dll=False, next_dll=False)
    game("read")
    assert game("read") == REST
    game.ai("SOUTH")
    assert game("read") == REST


def test_the_game_reads_the_ai_on_its_turn_and_the_player_otherwise(play):
    game = play()
    game.hold(CROSS, x=65535)
    assert game("read") == "x=65535 y=32767 rx=32767 ry=32767 rz=0 pov=-1 b0"
    assert not game.turn.heard(game.pid)
    game.hold()
    assert game.ai_reads("EAST", ly=1.0) == "x=32767 y=0 rx=32767 ry=32767 rz=0 pov=-1 b1"
    assert game.turn.heard(game.pid)
    game.hold(CROSS)  # the player's presses stay out of the AI's turn
    assert game.ai_reads("EAST", ly=1.0).endswith("pov=-1 b1")
    game.turn.player()
    assert game.player_reads() == REST + " b0"
    assert not game.turn.heard(game.pid)


@pytest.mark.parametrize(
    ("buttons", "sticks", "seen"),
    [
        (("SOUTH", "WEST", "NORTH"), {}, "pov=-1 b0 b2 b3"),
        (("LEFT_SHOULDER", "RIGHT_SHOULDER"), {"lt": 1.0, "rt": 1.0}, "pov=-1 b4 b5 b6 b7"),
        (("BACK", "START", "LEFT_THUMB", "RIGHT_THUMB", "GUIDE"), {}, "pov=-1 b8 b9 b10 b11 b12"),
        (("DPAD_UP",), {}, "pov=0"),
        (("DPAD_UP", "DPAD_RIGHT"), {}, "pov=4500"),
        (("DPAD_RIGHT",), {}, "pov=9000"),
        (("DPAD_DOWN", "DPAD_LEFT"), {}, "pov=22500"),
        (("DPAD_LEFT", "DPAD_RIGHT"), {}, "pov=-1"),
        ((), {"lx": -1.0, "ly": -1.0, "rx": 1.0, "ry": 1.0}, "x=0 y=65535 rx=65535 ry=0 rz=0 pov=-1"),
    ],
)
def test_every_control_arrives_as_the_games_wrapper_numbers_it(play, buttons, sticks, seen):
    assert play().ai_reads(*buttons, **sticks).endswith(seen)


@pytest.mark.parametrize(("move", "number"), [("confirm", 2), ("cancel", 3), ("crouch", 3)])
def test_the_ais_moves_arrive_as_the_buttons_this_game_acts_on(play, tmp_path, move, number):
    """From the shipped profile through the AI player and its Governor. In this game 2 is punch or confirm, 3 is crouch
    or cancel, and 0, which the usual "confirm" presses, is first person view."""
    frames = frames_of(tmp_path, move)
    assert {len(frame.buttons) for frame in frames} == {0, 1}
    pressed = next(frame for frame in frames if frame.buttons)
    assert play().ai_reads(*pressed.buttons).endswith(f"pov=-1 b{number}")


def frames_of(tmp_path, move):
    sys.path.insert(0, str(KIT.parents[2] / "scripts"))
    import ai_pad
    import ai_player

    from aether.control.adapters import DryRunAdapter
    from aether.control.governor import Governor
    from aether.control.intent_log import IntentLog
    from aether.control.motor import MotorModel
    from aether.control.policy import GovernorConfig
    from aether.control.safety import KillSwitch

    profiles = json.loads((KIT.parents[2] / "scripts/installed-game-profiles.json").read_text(encoding="utf-8"))
    (section,) = (p["ai_pad"] for p in profiles if p["id"] == "mgs")
    out = DryRunAdapter()
    gov = Governor(
        GovernorConfig(), MotorModel(seed=1), out, IntentLog(tmp_path / "s.jsonl"), KillSwitch(), lambda: True
    )
    player = ai_player.AIPlayer(gov, lambda: None, None)
    player.buttons = dict(ai_pad.from_profile(section).buttons)
    player.start()
    player.send(move)
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        gov.tick()
        time.sleep(0.004)
    player.stop()
    return list(out.frames)


def test_the_ai_uses_the_range_the_game_asked_for(play):
    game = play(how="range")
    assert game.ai_reads(lx=1.0, ly=1.0).startswith("x=1000 y=-1000 ")


def test_no_button_stays_down_across_a_handover_either_way(play):
    game = play()
    game.hold(CROSS, pov=0)
    assert game("read").endswith("pov=0 b0")
    game.ai("SOUTH", "DPAD_UP")  # both hold the same controls: the game must still see them let go
    assert game("read") == REST
    assert game.ai_reads("SOUTH", "DPAD_UP").endswith("pov=0 b0")
    game.turn.player()
    assert game("read") == REST
    game.hold()
    assert game.player_reads() == REST


def test_takeback_drops_what_the_ai_had_going(play):
    game = play()
    assert game.ai_reads("SOUTH", lx=1.0).endswith("b0")
    game.turn.player()
    for _ in range(30):
        assert game("read") == REST
        time.sleep(0.004)


def test_buffered_reads_change_hands_without_a_stuck_button(play):
    game = play(how="buffered")
    game.hold(CROSS)
    assert game("events 32").endswith("b0")
    game.ai("EAST")
    assert game("events 32") == "n=1 " + REST  # the player's button comes up
    time.sleep(GAP)
    game.ai("EAST")
    assert game("events 32") == f"n=1 {REST} b1"
    assert game("events 32") == f"n=0 {REST} b1"
    game.hold(CIRCLE)
    game.hold(CROSS | CIRCLE)
    game.ai("EAST")
    assert game("events 32") == f"n=0 {REST} b1"
    game.turn.player()
    assert game("events 32") == "n=1 " + REST
    time.sleep(GAP)
    assert game("events 32") == f"n=2 {REST} b0 b1"  # what the player holds now, not what was pressed meanwhile
    game.hold()
    assert game("events 32") == "n=2 " + REST


def test_a_small_buffer_still_gets_every_release(play):
    game = play(how="buffered")
    game.ai("SOUTH", "EAST", "WEST")
    game("events 1")
    time.sleep(GAP)
    game.ai("SOUTH", "EAST", "WEST")
    for _ in range(3):
        said = game("events 1")
    assert said == f"n=1 {REST} b0 b1 b2"
    game.turn.player()
    game("events 1")
    time.sleep(GAP)
    for _ in range(3):
        said = game("events 1")
    assert said.endswith(REST)


def test_a_console_that_stops_answering_gives_the_game_back(play):
    game = play()
    game.hold(CROSS)
    assert game.ai_reads("EAST").endswith("b1")
    time.sleep(STALE)
    assert game("read") == REST
    assert game.player_reads() == REST + " b0"


def test_a_console_opened_again_reaches_the_game_that_stayed_open(play):
    game = play()
    assert game.ai_reads("EAST").endswith("b1")
    game.console_closes()
    time.sleep(STALE)
    assert game.player_reads() == REST
    game.console_starts()
    assert game.ai_reads("SOUTH").endswith("b0")
    assert game.turn.heard(game.pid)


@pytest.mark.skipif(not WINDOWS, reason="what Windows itself does")
def test_a_block_loses_its_name_with_its_last_handle_even_while_it_is_in_use():
    """Why the DLL keeps its handle: with only a view, a console opened again would get another block."""
    import ctypes as ct

    api, name = ct.WinDLL("kernel32"), "Local\\AetherPadTurnNameTest"
    for call in (api.CreateFileMappingW, api.OpenFileMappingW, api.MapViewOfFile):
        call.restype = ct.c_void_p
    first = ct.c_void_p(api.CreateFileMappingW(ct.c_void_p(-1), None, 4, 0, 64, name))
    view = ct.c_void_p(api.MapViewOfFile(first, 2, 0, 0, ct.c_size_t(64)))
    second = ct.c_void_p(api.OpenFileMappingW(2, False, name))
    assert view and second
    api.CloseHandle(first)
    api.CloseHandle(second)
    assert not api.OpenFileMappingW(2, False, name)
    api.UnmapViewOfFile(view)


def test_a_write_that_never_finishes_gives_the_game_back(play):
    game = play()
    assert game.ai_reads("EAST").endswith("b1")
    game.turn.view[4:8] = (game.turn.seq + 1).to_bytes(4, "little")
    time.sleep(STALE)
    assert game.player_reads() == REST


def test_the_players_controller_can_drop_out_on_the_ais_turn(play):
    game = play()
    assert game.ai_reads("EAST").endswith("b1")
    game("plug 0 0")
    assert game.ai_reads("EAST").endswith("b1")
    game.turn.player()
    game("read")
    time.sleep(GAP)
    assert game("read") == "lost"
    game("plug 0 1")
    assert game("read") == REST


def test_the_ais_own_pad_does_not_matter_to_the_game(play):
    game = play()
    assert game.ai_reads("EAST").endswith("b1")
    game("plug 2 0")
    assert game.ai_reads("SOUTH").endswith("b0")
    alone = play(DS5)  # and with no AI pad there at all
    assert alone.ai_reads("EAST").endswith("b1")
    alone.turn.player()
    assert alone.player_reads() == REST


@pytest.mark.parametrize("ai_pad", [X360, DS4])
def test_an_ai_pad_plugged_in_first_does_not_take_the_players_place(play, ai_pad):
    play(f"{ai_pad},{DS5}", expect=DS5)
    play(ai_pad, expect=ai_pad)  # alone, it is still the game's controller


def test_another_games_turn_is_not_this_games(play):
    game = play()
    game.turn.ai(GamepadFrame(buttons=frozenset({"SOUTH"})), game.pid + 4)
    time.sleep(GAP)
    assert game.player_reads() == REST


def test_the_log_is_written_only_when_asked_for(play):
    game = play()
    game.ai_reads("SOUTH")
    assert not list(game.folder.glob("*.log"))


def test_the_windows_directinput_is_used_when_the_game_had_no_other(play):
    game = play(how="keyboard", expect="keyboard 00000000 pads 0", next_dll=False)
    assert game.process.poll() is None
