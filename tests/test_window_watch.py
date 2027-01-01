"""The window tracker, fed synthetic sweeps and hints: no real window, process or game.

The Win32 shell (hooks, EnumWindows) is exercised only through stand-ins here; its behaviour on a real
desktop is a separate, live check.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import window_watch  # noqa: E402
from window_watch import WindowRecord, WindowTracker, pick_game_window  # noqa: E402


def rec(hwnd, area=1000, visible=True, cloaked=False, iconic=False):
    return WindowRecord(hwnd, visible, cloaked, iconic, area)


def test_the_window_event_callback_matches_the_seven_argument_wineventproc():
    import inspect

    source = inspect.getsource(window_watch.WindowWatcher._pump)
    assert window_watch.WINEVENT_ARGS == 7
    assert "WINFUNCTYPE(None, c_void_p, DWORD, HWND, LONG, LONG, DWORD, DWORD)" in source
    assert "DWORD, DWORD, DWORD)" not in source.split("proc_type", 1)[1].split("\n", 1)[0]

    def callback(_hook, event, hwnd, id_object, id_child, _thread, _time):
        return event, hwnd, id_object, id_child

    assert callback(None, 1, 2, 0, 0, 3, 4) == (1, 2, 0, 0)
    with pytest.raises(TypeError):
        callback(None, 1, 2, 0, 0, 3, 4, 5)


def test_the_largest_visible_uncloaked_window_is_the_game():
    assert pick_game_window([rec(1, 500), rec(2, 900), rec(3, 2000)]).hwnd == 3
    assert pick_game_window([rec(1, 500), rec(2, 900, cloaked=True)]).hwnd == 1
    assert pick_game_window([rec(1, 500, visible=False), rec(2, 900)]).hwnd == 2
    assert pick_game_window([]) is None
    assert pick_game_window([rec(1, cloaked=True)]) is None


def test_a_minimized_window_is_still_the_game_window():
    tracker = WindowTracker()
    assert tracker.observe_sweep([rec(7, iconic=True)]) == [("found", 7), ("minimized", True)]
    assert tracker.hwnd == 7 and tracker.minimized


def test_a_recreated_window_rebinds_instead_of_disconnecting():
    tracker = WindowTracker()
    tracker.observe_sweep([rec(7)])
    assert tracker.observe_sweep([rec(9)]) == [("recreated", 7, 9)]
    assert tracker.hwnd == 9
    assert tracker.observe_sweep([rec(9)]) == []


def test_a_window_that_goes_away_is_lost_once():
    tracker = WindowTracker()
    tracker.observe_sweep([rec(7, iconic=True)])
    assert tracker.observe_sweep([]) == [("minimized", False), ("lost", 7)]
    assert tracker.hwnd is None and not tracker.minimized
    assert tracker.observe_sweep([]) == []


def test_minimize_edges_come_from_the_sweep_too():
    tracker = WindowTracker()
    tracker.observe_sweep([rec(7)])
    assert tracker.observe_sweep([rec(7, iconic=True)]) == [("minimized", True)]
    assert tracker.observe_sweep([rec(7)]) == [("minimized", False)]


def test_event_hints_only_nudge_the_current_window():
    tracker = WindowTracker()
    tracker.observe_sweep([rec(7)])
    assert tracker.observe_event("minimize_start", 7) == [("minimized", True)]
    assert tracker.observe_event("minimize_end", 7) == [("minimized", False)]
    assert tracker.observe_event("minimize_start", 99) == []
    assert tracker.observe_event("destroy", 7) == [] and tracker.suspect
    # the sweep settles a destroy: a successor means recreated, not lost
    assert tracker.observe_sweep([rec(8)]) == [("recreated", 7, 8)]
    assert not tracker.suspect


def test_a_destroy_with_no_successor_is_a_loss_at_the_sweep():
    tracker = WindowTracker()
    tracker.observe_sweep([rec(7)])
    tracker.observe_event("destroy", 7)
    assert tracker.observe_sweep([]) == [("lost", 7)]


def test_the_watcher_polls_sweeps_and_reports_process_death(monkeypatch):
    windows = {1234: [rec(50)]}
    monkeypatch.setattr(window_watch, "enumerate_pid_windows", lambda pid: windows.get(pid, []))
    alive = {"value": True}
    monkeypatch.setattr(window_watch, "process_alive", lambda pid: alive["value"])
    watcher = window_watch.WindowWatcher(1234, sweep_s=0.25)
    assert watcher.poll(now=10.0) == [("found", 50)]
    assert watcher.poll(now=10.1) == []  # too soon for another sweep
    windows[1234] = [rec(60)]
    assert watcher.poll(now=10.3) == [("recreated", 50, 60)]
    alive["value"] = False
    windows[1234] = []
    assert watcher.poll(now=10.6) == [("lost", 60)]
    assert watcher.alive is False and watcher.hwnd is None
