"""SYNTHETIC tests for nav_gate.Gate (the runner's supervision rules). No game, no input."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import nav_gate as ng  # noqa: E402
import telemetry as tl  # noqa: E402
import trail as tr  # noqa: E402


def gs(x=0, z=0, life=256, stage="s00a", alert=0):
    return tl.GameState(0.0, stage=stage, x=x, z=z, life=life, alert=alert, raw={})


def test_stage_change_is_checked_first_even_on_a_skip_label():
    g = ng.Gate()
    assert g.decide(gs(stage="s01a"), "black", 1, 0.0).kind == "candidate"
    assert ng.Gate().decide(gs(stage="d01a", life=0), "continue", 1, 0.0).kind == "candidate"


def test_space_only_for_codec_or_black_with_a_fresh_frame_and_a_still_player():
    g = ng.Gate()
    g.decide(gs(), "play", 1, 0.0)
    assert g.decide(gs(), "codec", 2, 0.1).kind == "skip"
    assert g.decide(gs(x=3000), "codec", 3, 0.2).kind == "nav"  # moving: not a cutscene
    assert ng.Gate().decide(gs(), "no_radar", 1, 0.0).kind == "nav"  # the pixel guess never triggers Space
    h = ng.Gate()
    h.decide(gs(), "codec", 5, 0.0)
    assert h.decide(gs(), "codec", 5, 5.0).kind == "nav"  # the frame did not advance for 5 s: label is stale


def test_hunted_never_skips():
    g = ng.Gate()
    g.decide(gs(), "play", 1, 0.0)
    assert g.decide(gs(alert=3), "codec", 2, 0.1).kind == "nav"


def test_skip_budget_ends_the_run():
    g = ng.Gate()
    g.decide(gs(), "codec", 0, 0.0)
    end = None
    for k in range(1, 400):
        a = g.decide(gs(), "codec", k, k * 0.1)
        if a.kind == "stop":
            end = a
            break
    assert end is not None and "skipping" in end.why


def test_start_only_on_continue_screen_with_life_zero_debounced():
    g = ng.Gate()
    g.decide(gs(), "play", 1, 0.0)
    assert g.decide(gs(life=0), "play", 2, 0.1).kind == "wait"  # one read: not confirmed
    assert g.decide(gs(life=0), "play", 3, 0.2).kind == "wait"
    assert g.decide(gs(life=0), "play", 4, 0.3).kind == "wait"  # confirmed dead but no Continue screen yet
    assert g.decide(gs(life=0), "continue", 5, 0.4).kind == "start"
    assert g.decide(gs(life=0), "continue", 6, 0.5).kind == "wait"  # at most one tap per second
    assert g.decide(gs(life=0), "continue", 7, 1.6).kind == "start"
    assert g.decide(gs(life=64), "play", 8, 2.0).kind == "respawned"
    assert g.game_overs == 1


def test_dead_without_a_continue_screen_stops():
    g = ng.Gate()
    end = None
    for k in range(1, 400):
        a = g.decide(gs(life=0), "play", k, k * 0.1)
        if a.kind == "stop":
            end = a
            break
    assert end is not None and "Continue" in end.why


def test_game_over_limit():
    g = ng.Gate()
    t = 0.0
    last = None
    for n in range(ng.MAX_GAME_OVERS + 1):
        g.decide(gs(), "play", 10 * n + 1, t)
        for k in range(3):
            t += 0.1
            last = g.decide(gs(life=0), "play", 10 * n + 2 + k, t)
        t += 0.1
        g.decide(gs(life=64), "play", 10 * n + 8, t)
    assert last.kind == "stop" and "limit" in last.why


def test_startup_continue_screen_is_not_counted_as_a_game_over():
    g = ng.Gate()
    for k in range(3):
        g.decide(gs(life=0), "continue", k, k * 0.1)
    assert g.game_overs == 0


def test_telemetry_gap_waits_then_stops():
    g = ng.Gate()
    assert g.decide(None, "play", 1, 0.0).kind == "wait"
    assert g.decide(None, "play", 2, 1.0).kind == "wait"
    assert g.decide(None, "play", 3, 3.5).kind == "stop"
    h = ng.Gate()
    h.decide(None, "play", 1, 0.0)
    assert h.decide(gs(x=10), "play", 2, 1.0).kind == "nav"  # a one-second gap recovers


def test_stall_counts_play_time_only():
    g = ng.Gate()
    g.decide(gs(), "play", 1, 0.0)
    for k in range(2, 20):  # a long skip stretch must not count as a stall
        g.decide(gs(), "codec", k, k * 1.0)
    assert g.decide(gs(), "play", 30, 19.5).kind in ("nav", "stop")
    h = ng.Gate()
    h.decide(gs(), "play", 1, 0.0)
    assert h.decide(gs(), "play", 2, 16.0).kind == "stop"


# --- safe exit (SYNTHETIC) ----------------------------------------------------------------------------------------
def gso(o2, life=256, stage="s00a", x=0):
    return tl.GameState(0.0, stage=stage, x=x, z=0, life=life, alert=0, raw={"o2": o2})


def test_before_stop_exits_when_oxygen_is_below_full():
    """SYNTHETIC: before stop exits when oxygen is below full."""
    g = ng.Gate()
    a = g.before_stop(gso(700), "blocked: 40 stuck steps", 10.0)
    assert a.kind == "exit" and "700" in a.why
    assert g.before_stop(gso(700), "blocked again", 11.0).kind == "stop"  # only one exit per run


def test_before_stop_just_stops_with_full_oxygen_or_no_reading():
    """SYNTHETIC: before stop just stops with full oxygen or no reading."""
    assert ng.Gate().before_stop(gso(1024), "cap", 1.0).kind == "stop"
    assert ng.Gate().before_stop(tl.GameState(0.0, stage="s00a", x=0, z=0, life=256, raw={}), "cap", 1.0).kind == "stop"
    assert ng.Gate().before_stop(None, "cap", 1.0).kind == "stop"


def test_before_stop_exits_when_oxygen_is_falling_even_if_still_near_full():
    """SYNTHETIC: before stop exits when oxygen is falling even if still near full."""
    g = ng.Gate()
    for k, o2 in enumerate((1024, 1015, 1003)):
        g.decide(gso(o2), "play", k, k * 1.0)
    assert g.o2_falling(2.0)
    assert g.before_stop(gso(1003), "no movement for 15 s", 2.0).kind == "exit"


def test_before_stop_never_exits_for_stops_it_must_not_act_on():
    """SYNTHETIC: before stop never exits for stops it must not act on."""
    for why in ("stop_file", "focus_loss", "refused", "exception: X", "telemetry lost for 3 s", "new_scene_candidate"):
        assert ng.Gate().before_stop(gso(500), why, 1.0).kind == "stop", why
    assert ng.Gate().before_stop(gso(500, life=0), "cap", 1.0).kind == "stop"  # dead: nothing to save
    assert ng.Gate().before_stop(gso(500, stage="s01a"), "cap", 1.0).kind == "stop"


def test_exit_check_runs_until_oxygen_is_back_then_stops():
    """SYNTHETIC: exit check runs until oxygen is back then stops."""
    g = ng.Gate()
    assert g.exit_check(gso(600), 0.0).kind == "stop"  # no exit was started
    g.before_stop(gso(600), "cap", 0.0)
    assert g.exit_check(gso(600), 1.0).kind == "exit"
    assert g.exit_check(gso(900), 2.0).kind == "exit"
    done = g.exit_check(gso(1024), 3.0)
    assert done.kind == "stop" and "restored" in done.why


def test_exit_check_is_bounded_and_ends_on_death_stage_change_or_lost_telemetry():
    """SYNTHETIC: exit check is bounded and ends on death stage change or lost telemetry."""

    def started():
        g = ng.Gate()
        g.before_stop(gso(600), "cap", 0.0)
        return g

    late = started().exit_check(gso(600), ng.EXIT_BUDGET_S + 1)
    assert late.kind == "stop" and "budget" in late.why
    assert started().exit_check(gso(600, life=0), 1.0).kind == "stop"
    assert started().exit_check(gso(600, stage="s01a"), 1.0).kind == "stop"
    g = started()
    assert g.exit_check(None, 1.0).kind == "exit"  # one miss is tolerated
    assert g.exit_check(None, 1.0 + ng.EXIT_MISS_S + 0.1).kind == "stop"
    noo2 = tl.GameState(0.0, stage="s00a", x=0, z=0, life=256, raw={})
    g = started()
    assert g.exit_check(noo2, 1.0).kind == "exit"  # one oxygen miss is tolerated too
    assert g.exit_check(noo2, 1.0 + ng.EXIT_MISS_S + 0.1).kind == "stop"


class _FakeRun:
    """SYNTHETIC harness for run_safe_exit: scripted readings, a fake clock and a fake output that records releases."""

    def __init__(self, o2s, move_results=None, stop_after=None, focus_lost_after=None):
        self.o2s, self.t, self.moves, self.events, self.released = list(o2s), 0.0, [], [], 0
        self.results = list(move_results or [])
        self.stop_after, self.focus_lost_after = stop_after, focus_lost_after
        self.gate = ng.Gate()
        self.steps_taken = 0

    def read(self):
        o2 = self.o2s[0] if len(self.o2s) == 1 else self.o2s.pop(0)
        return gso(o2)

    def now(self):
        self.t += 0.5
        return self.t

    def exit_step(self, gs):
        self.steps_taken += 1
        return tr.Move("move", frozenset({"DPAD_LEFT"}), 0.1, "exit: toward the surface")

    def run_move(self, mv):
        self.moves.append(mv)
        return self.results.pop(0) if self.results else "ok"

    def call(self, cause="blocked: 40 stuck steps"):
        return ng.run_safe_exit(
            cause,
            read=self.read,
            gate=self.gate,
            exit_step=self.exit_step,
            now=self.now,
            stop_requested=lambda: self.stop_after is not None and len(self.moves) >= self.stop_after,
            focused=lambda: not (self.focus_lost_after is not None and len(self.moves) >= self.focus_lost_after),
            run_move=self.run_move,
            emit=lambda kind, **kw: self.events.append(kind),
            release=lambda: setattr(self, "released", self.released + 1),
        )


def test_safe_exit_walks_until_oxygen_is_back_and_releases_the_keys():
    """SYNTHETIC: safe exit walks until oxygen is back and releases the keys."""
    r = _FakeRun([600, 600, 700, 800, 900, 1024, 1024])
    info = r.call()
    assert info["result"].startswith("exit over: oxygen restored") and info["steps"] >= 3
    assert r.events[0] == "exit_start" and r.events[-1] == "exit_end" and r.released == 1


def test_safe_exit_releases_on_refusal_focus_loss_and_stop_file():
    """SYNTHETIC: safe exit releases on refusal focus loss and stop file."""
    refused = _FakeRun([600], move_results=["ok", "refused"])
    assert refused.call()["result"] == "refused" and refused.released == 1 and len(refused.moves) == 2
    lost = _FakeRun([600], focus_lost_after=2)
    assert lost.call()["result"] == "focus_loss" and lost.released == 1
    stopped = _FakeRun([600], stop_after=1)
    assert stopped.call()["result"] == "stop_file" and stopped.released == 1


def test_safe_exit_ends_at_its_time_budget_with_the_keys_released():
    """SYNTHETIC: safe exit ends at its time budget with the keys released."""
    r = _FakeRun([600])
    r.now = lambda: (setattr(r, "t", r.t + 2.0), r.t)[1]  # 2 s per clock read: the 25 s budget runs out
    info = r.call()
    assert "budget" in info["result"] and r.released == 1 and info["steps"] < 40


def test_safe_exit_never_starts_for_stop_file_focus_loss_or_full_oxygen():
    """SYNTHETIC: safe exit never starts for stop file focus loss or full oxygen."""
    for cause in ("stop_file", "focus_loss", "refused"):
        r = _FakeRun([500])
        assert r.call(cause) is None and r.moves == [] and r.events == [] and r.released == 1
    full = _FakeRun([1024])
    assert full.call("cap") is None and full.moves == []


def test_safe_exit_reports_an_exception_and_still_releases():
    """SYNTHETIC: safe exit reports an exception and still releases."""
    r = _FakeRun([600])
    r.exit_step = lambda gs: (_ for _ in ()).throw(RuntimeError("boom"))
    info = r.call()
    assert "exit_failed" in r.events and r.released == 1 and "exception" in info["result"]


def test_exit_check_tolerates_a_short_gap_in_the_oxygen_reading_like_a_position_gap():
    """SYNTHETIC: one missing o2 key does not end the exit; a gap longer than EXIT_MISS_S does; a returning reading
    resets the gap."""
    g = ng.Gate()
    g.before_stop(gso(600), "cap", 0.0)
    nogap = tl.GameState(0.0, stage="s00a", x=0, z=0, life=256, raw={})
    assert g.exit_check(nogap, 1.0).kind == "exit"
    assert g.exit_check(gso(700), 1.5).kind == "exit"  # reading back: the gap clock restarts
    assert g.exit_check(nogap, 2.0).kind == "exit"
    assert g.exit_check(nogap, 2.0 + ng.EXIT_MISS_S + 0.1).kind == "stop"


def test_exit_is_not_over_while_the_player_is_still_below_the_surface():
    """SYNTHETIC: full oxygen that has not started to fall yet does not end the exit while the height reads below the
    surface line; at or above it, it does."""
    g = ng.Gate()
    g.before_stop(gso(600), "cap", 0.0)
    deep = tl.GameState(0.0, stage="s00a", x=0, y=-1800, z=0, life=256, raw={"o2": 1024})
    assert g.exit_check(deep, 1.0).kind == "exit"
    up = tl.GameState(0.0, stage="s00a", x=0, y=0, z=0, life=256, raw={"o2": 1024})
    assert g.exit_check(up, 2.0).kind == "stop"


@pytest.mark.skipif(sys.platform != "win32", reason="nav_runner imports the Windows focus helpers at module level")
def test_load_o2_profile_falls_back_to_none_on_any_bad_input(tmp_path):
    """SYNTHETIC: nav_runner.load_o2_profile gives None (budget rule off) for no path, a missing file, bad JSON and
    non-dict rows, and a profile for a good file. No game, no input."""
    import nav_runner as nr  # noqa: PLC0415

    pts = [{"x": 0, "z": 0, "t": 1.0}, {"x": 1, "z": 0, "t": 2.0}]
    assert nr.load_o2_profile(pts, None) is None
    assert nr.load_o2_profile(pts, tmp_path / "missing.jsonl") is None
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json\n", encoding="utf-8")
    assert nr.load_o2_profile(pts, bad) is None
    rows = tmp_path / "rows.jsonl"
    rows.write_text("[1, 2]\n3\n", encoding="utf-8")
    assert nr.load_o2_profile(pts, rows) == [None, None]
    good = tmp_path / "good.jsonl"
    good.write_text(
        '{"t": 1.0, "s": ["s00a", 0, 0, 0, 1, 0, 900]}\n{"t": 2.0, "s": ["s00a", 0, 0, 0, 1, 0, 800]}\n',
        encoding="utf-8",
    )
    assert nr.load_o2_profile(pts, good) == [900, 800]
