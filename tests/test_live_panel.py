"""SYNTHETIC match state drawn in a real Tk window where a display exists."""

import math
import sys
from dataclasses import replace
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from live_panel import HEIGHT, WIDTH, LivePanel, spot  # noqa: E402
from live_state import Car, MatchState  # noqa: E402

ME = Car("You", "blue", True, (0, -2000, 17), math.pi / 2, 0, 33, False)
STATE = MatchState("Active", 65.0, False, 2, 1, (0, 0, 93), 0, (ME, replace(ME, team="orange", you=False)))


def test_the_pitch_is_seen_from_above_with_blues_goal_on_the_left():
    assert spot((0, 0, 0)) == (WIDTH / 2, HEIGHT / 2)
    assert spot((0, -5120, 0))[0] < WIDTH / 4 and spot((0, 5120, 0))[0] > WIDTH * 3 / 4
    assert spot((4096, 0, 0))[1] < HEIGHT / 4  # left-handed axes: +x is to the left of a car facing +y
    for far in (1e6, -1e6):
        x, y = spot((far, far, 0))
        assert 0 < x < WIDTH and 0 < y < HEIGHT


def test_it_shows_only_while_there_is_data():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    try:
        dock, bar = tk.Frame(root), tk.Frame(root)
        bar.pack()
        dock.pack(fill="both")
        chat = tk.Frame(dock, width=300, height=120)
        chat.pack(side="left", fill="both", expand=True)
        panel = LivePanel(dock, bar, chat, "#000000", "#ffffff")
        panel.show(None)
        assert not panel.canvas.winfo_manager()
        panel.show(STATE)
        root.update()
        assert panel.canvas.winfo_manager() == "pack" and "BLUE 2 : 1 ORANGE   1:05   BOOST 33" in panel.text.get()
        drawn = len(panel.canvas.find_all())
        panel.show(replace(STATE, ball_xyz=None, cars=(replace(ME, demolished=True),)))
        assert len(panel.canvas.find_all()) < drawn
        panel.show(None)
        assert not panel.canvas.winfo_manager() and not panel.label.winfo_manager()
    finally:
        root.destroy()
