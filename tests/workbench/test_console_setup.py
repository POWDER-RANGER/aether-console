"""Console window, play-view and output decisions (scripts/console_setup.py) and the renamed launcher. SYNTHETIC."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import console_setup as cs  # noqa: E402
from game_catalog import local_catalog  # noqa: E402

from aether.control.input_profile import load_input_profile  # noqa: E402

MGS1 = load_input_profile(ROOT / "game-packs" / "mgs1" / "input-profile.json")


@pytest.mark.parametrize(
    ("area", "expect_w", "expect_h"),
    [((0, 0, 1920, 1040), 1766, 957), ((0, 0, 3840, 2120), 3533, 1950), ((0, 0, 1280, 680), 1178, 626)],
)
def test_console_opens_at_a_share_of_the_work_area_not_capped(area, expect_w, expect_h):
    width, height, x, y = cs.console_geometry(*area)
    assert (width, height) == (expect_w, expect_h)
    assert width > 950 and height > 600  # the old cap was 950x775
    assert x == (area[2] - width) // 2 and y == (area[3] - height) // 2


def test_console_on_a_small_or_offset_monitor_stays_inside_it():
    assert cs.console_geometry(0, 0, 600, 400) == (600, 400, 0, 0)
    width, height, x, y = cs.console_geometry(1920, -200, 3200, 824)
    assert 1920 <= x and x + width <= 3200 and -200 <= y and y + height <= 824


@pytest.mark.parametrize(
    ("room", "game", "box"),
    [
        ((1608, 900), (800, 600), (209, 4, 1189, 892)),  # 4:3 in a wide room: full height
        ((800, 1000), (800, 600), (4, 203, 792, 594)),  # tall room: full width
        ((1600, 900), (1920, 1080), (7, 4, 1585, 892)),  # 16:9 game
    ],
)
def test_fit_aspect_keeps_the_game_shape_and_fills_one_side(room, game, box):
    x, y, w, h = cs.fit_aspect(*room, *game)
    assert abs(w / h - game[0] / game[1]) < 0.01
    assert w <= room[0] - 8 and h <= room[1] - 8
    assert (w == room[0] - 8) or (h == room[1] - 8) or abs(w - (room[0] - 8)) <= 1 or abs(h - (room[1] - 8)) <= 1
    assert (x, y) == ((room[0] - w) // 2, (room[1] - h) // 2)
    assert (x, y, w, h) == box


def test_fit_aspect_refuses_an_empty_game():
    with pytest.raises(ValueError):
        cs.fit_aspect(800, 600, 0, 600)


@pytest.mark.parametrize(
    ("argv", "profile", "kind"),
    [
        ([], MGS1, "kbm"),  # the profile decides: keyboard is the path shown to work for this game
        (["--pad"], MGS1, "x360"),
        (["--ds4"], MGS1, "ds4"),
        (["--story-keys"], MGS1, "kbm"),
        (["--keyboard"], None, "none"),  # never a guessed key map
        ([], None, "x360"),  # no profile: the previous default
        (["--keyboard", "--pad"], MGS1, "none"),
    ],
)
def test_output_plan(argv, profile, kind):
    assert cs.output_plan(argv, profile).kind == kind


def test_output_plan_names_a_profile_that_failed_to_load():
    plan = cs.output_plan(["--keyboard"], None, "bad label")
    assert plan.kind == "none" and "bad label" in plan.reason
    assert "could not load (bad label)" in cs.output_plan([], None, "bad label").reason


def test_preflight_line_names_pad_output_missing_controls_and_focus():
    line = cs.preflight_line("dualsense", cs.output_plan([], MGS1), MGS1, focused=False)
    assert line.startswith("Preflight • Pad: dualsense • Output: keyboard, 11 keys (10 tested on the MSI)")
    assert "Not sent: WEST, NORTH" in line and line.endswith("Game not focused: no input is sent")
    pad = cs.preflight_line(None, cs.output_plan(["--pad"], MGS1), MGS1, focused=True, pad_late=True)
    assert "Pad: none seen" in pad and "virtual Xbox 360 pad" in pad and "restart the game" in pad
    assert "Not sent" not in pad and pad.endswith("Game focused")


def test_shipped_profile_names_the_input_profile(tmp_path):
    (card,) = [c for c in local_catalog(ROOT / "scripts", tmp_path, tmp_path) if c.input_profile]
    assert card.input_profile == ROOT / "game-packs" / "mgs1" / "input-profile.json"


def test_old_launcher_name_runs_the_aether_console():
    alias = (ROOT / "scripts" / "ranger_console.py").read_text(encoding="utf-8")
    assert 'with_name("aether_console.py")' in alias and "Console(" not in alias
    console = (ROOT / "scripts" / "aether_console.py").read_text(encoding="utf-8")
    assert 'root.title("Æther Console")' in console and "RANGER CONSOLE" not in console
    assert "min(950" not in console  # no fixed window cap
    assert '{"DPAD_RIGHT": "RIGHT"}' not in console  # no one-key map
