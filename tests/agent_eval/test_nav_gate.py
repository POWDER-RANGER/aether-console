"""SYNTHETIC tests for nav_gate.Gate (the runner's supervision rules). No game, no input."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import nav_gate as ng  # noqa: E402
import telemetry as tl  # noqa: E402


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
