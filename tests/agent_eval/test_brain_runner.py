"""SYNTHETIC tests for brain_runner: fake telemetry, fake frame labels, fake clock and a fake adapter behind the real
LatchedOutput. No game, no window, no key is ever sent. They show the supervision and the move execution logic; they say
nothing about the live game (every live path is UNVERIFIED)."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(ROOT / "src")]

import brain_runner as br  # noqa: E402
import skills.base as sb  # noqa: E402
import telemetry as tl  # noqa: E402
from brain import load_combos  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from skills.base import Move, Step  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += max(s, 0.001)


class Adapter:
    """Records what would have been sent (the real adapter presses keys; this one never does)."""

    def __init__(self):
        self.applied, self.neutrals = [], 0

    def apply(self, frame):
        self.applied.append(frozenset(frame.buttons))

    def neutral(self):
        self.neutrals += 1


class FakeBrain:
    def __init__(self, fn=None):
        self.fn = fn or (lambda ctx: Move("move", frozenset({"DPAD_UP"}), 0.2, "scripted"))
        self.ctxs, self.resets, self.undos = [], 0, 0
        self.last = type("L", (), {"skill": "fake"})()
        self.stats = {}

    def step(self, ctx):
        self.ctxs.append(ctx)
        return self.fn(ctx)

    def reset(self):
        self.resets += 1

    def undo_tap(self):
        self.undos += 1


def make(brain=None, *, focused=lambda t: True, gs=None, label=lambda t: "play", stop=lambda t: False, mapped=None,
         armed=True, **kw):  # fmt: skip
    clock, adapter, events = Clock(), Adapter(), []
    seq = [0]

    def read_gs():
        return (gs or default_gs)(clock.t)

    def latest():
        seq[0] += 1
        return (None, label(clock.t), seq[0])

    out = LatchedOutput(adapter, lambda: focused(clock.t), clock=clock.now)
    if armed:
        out.arm("test")
    io = br.Io(
        read_gs=read_gs,
        read_world=lambda: None,
        latest=latest,
        out=out,
        focused=lambda: focused(clock.t),
        stop_requested=lambda: stop(clock.t),
        now=clock.now,
        sleep=clock.sleep,
        emit=lambda kind, **f: events.append((kind, f)),
        mapped=mapped,
    )
    runner = br.Runner(brain or FakeBrain(), io, **kw)
    return runner, adapter, events, clock, out


def default_gs(t, stage="s00a", life=256, alert=0, x=None):
    return tl.GameState(
        t, stage=stage, x=int(t * 200) if x is None else x, y=0, z=0, life=life, max_life=256, alert=alert, raw={}
    )


# -- nothing is sent unless the game is in front -----------------------------------------------------------------------
def test_not_in_front_nothing_is_sent_and_the_run_stops_on_focus_loss():
    r, adapter, events, _, _ = make(focused=lambda t: False, cap_s=30)
    res = r.run()
    assert res["why"] == "focus_loss"
    assert adapter.applied == []
    assert r.brain.ctxs == []  # the brain was never even asked


def test_a_guard_that_is_not_armed_refuses_every_frame():
    r, adapter, _, _, out = make(armed=False, cap_s=30)
    assert r.execute(Move("move", frozenset({"DPAD_UP"}), 0.2)) == "refused"
    assert adapter.applied == [] and out.refused >= 1


def test_focus_loss_mid_run_stops_and_releases():
    r, adapter, _, clock, _ = make(focused=lambda t: t < 1.0, cap_s=30)
    res = r.run()
    assert res["why"] == "focus_loss"
    assert adapter.applied  # it did act while the game was in front
    assert clock.t < 1.5  # and stopped within a check period of the loss
    assert adapter.neutrals >= 1  # keys released on the way out


def test_stop_file_stops_the_run():
    r, adapter, _, _, _ = make(stop=lambda t: t > 0.5, cap_s=30)
    assert r.run()["why"] == "stop_file"
    assert adapter.neutrals >= 1


# -- cap ---------------------------------------------------------------------------------------------------------------
def test_cap_is_respected():
    r, adapter, _, clock, _ = make(cap_s=2.0)
    res = r.run()
    assert res["why"] == "cap" and res["outcome"] == "stopped:cap"
    assert 2.0 <= res["seconds"] <= 2.0 + 0.5  # at most one more move hold past the cap
    assert not res["goal_reached"]


# -- stages ------------------------------------------------------------------------------------------------------------
def staged(t):
    return default_gs(t, stage="s00a" if t < 2.0 else "s01a")


def test_a_stage_change_is_logged_not_fatal():
    r, adapter, events, _, _ = make(gs=staged, cap_s=5.0)
    res = r.run()
    assert res["why"] == "cap"  # the run went on past the change
    assert [(t["from"], t["to"]) for t in res["transitions"]] == [("s00a", "s01a")]
    assert 1.9 <= res["transitions"][0]["t"] <= 2.6
    assert res["stages_seen"] == ["s00a", "s01a"] and res["stages_reached"] == 2
    assert res["time_to_first_new_stage_s"] == res["transitions"][0]["t"]
    assert [k for k, _ in events].count("transition") == 1
    after = [c for c in r.brain.ctxs if c.gs.stage == "s01a"]
    assert after  # the brain kept acting in the new stage


def test_goal_stage_stops_with_a_candidate_not_a_clear():
    r, _, events, _, _ = make(gs=staged, cap_s=30, goal={"stage": "s01a"})
    res = r.run()
    assert res["why"] == "goal_reached" and res["goal_reached"]
    assert res["outcome"] == "goal_stage_candidate"
    assert "clear" not in res["outcome"]
    assert any(k == "goal" for k, _ in events)


def test_starting_inside_the_goal_stage_is_not_a_success():
    r, _, _, _, _ = make(cap_s=2.0, goal={"stage": "s00a"})
    res = r.run()
    assert res["why"] == "cap" and not res["goal_reached"]


def test_goal_new_stages_counts_entered_stages_only():
    assert not br.goal_reached({"new_stages": 2}, ["s01a"])
    assert br.goal_reached({"new_stages": 2}, ["s01a", "s02a"])
    assert br.goal_reached({"stage_in": ["s03a", "s01a"]}, ["s01a"])
    assert not br.goal_reached(None, ["s01a"])
    assert not br.goal_reached({"bogus": 1}, ["s01a"])  # an invalid goal never fires


def test_goal_problems():
    assert br.goal_problems(None) == [] and br.goal_problems({"stage": "s01a"}) == []
    assert br.goal_problems({"stage": ""}) and br.goal_problems({"new_stages": 0}) and br.goal_problems({"x": 1})
    assert br.goal_problems({"stage_in": []}) and br.goal_problems("s01a")


def test_stage_gate_carries_deaths_across_stages_and_restarts_the_stall_clock():
    g = br.StageGate()
    for k in range(3):
        g.decide(default_gs(k, "s00a", x=k * 500), "play", k + 1, float(k))
    g.gate.game_overs = 2
    a = g.decide(default_gs(3, "s01a", x=2000), "play", 5, 3.0)
    assert a.kind == "nav" and g.take_transition() == {"from": "s00a", "to": "s01a"}
    assert g.take_transition() is None and g.game_overs == 2
    # 14 s standing still in the new stage is still inside the stall budget (the clock restarted at the change)
    assert g.decide(default_gs(3, "s01a", x=2000), "play", 6, 17.0).kind == "nav"
    assert g.decide(default_gs(3, "s01a", x=2000), "play", 7, 19.5).kind == "stop"


# -- supervision (composed from nav_gate) ------------------------------------------------------------------------------
def test_codec_with_a_still_player_gets_a_space_tap_and_is_counted():
    r, adapter, _, _, _ = make(gs=lambda t: default_gs(t, x=100), label=lambda t: "codec" if t < 1 else "play", cap_s=3)
    res = r.run()
    assert frozenset({"EAST"}) in adapter.applied
    assert res["skips"] >= 1


def test_game_over_limit_stops_and_never_taps_start_off_the_continue_screen():
    def gs(t):
        return default_gs(t, life=256 if t < 1 else 0, x=int(t * 200))

    r, adapter, events, _, _ = make(
        gs=gs, label=lambda t: "continue" if t >= 1.5 else "play", cap_s=20, max_game_overs=0
    )
    res = r.run()
    assert res["why"].startswith("game over limit") and res["game_overs"] == 1
    assert frozenset({"START"}) not in adapter.applied  # stopped before any START tap


def test_respawn_resets_the_brain_and_start_is_tapped_on_the_continue_screen():
    def gs(t):
        return default_gs(t, life=256 if (t < 1 or t > 4) else 0, x=int(t * 200))

    r, adapter, events, _, _ = make(
        gs=gs, label=lambda t: "continue" if 1.5 <= t <= 4 else "play", cap_s=8, max_game_overs=3
    )
    res = r.run()
    assert frozenset({"START"}) in adapter.applied
    assert r.brain.resets >= 1 and res["respawns"] >= 1
    assert any(k == "game_over" for k, _ in events)


def test_telemetry_loss_stops():
    r, adapter, _, _, _ = make(gs=lambda t: default_gs(t) if t < 1 else None, cap_s=30)
    res = r.run()
    assert "telemetry lost" in res["why"]


# -- move execution ----------------------------------------------------------------------------------------------------
def test_combo_steps_run_in_order_and_release_between():
    mv = sb.combo([Step(frozenset({"EAST"}), 0.1, 0.05), Step(frozenset({"SOUTH"}), 0.1, 0.0)], "test combo")
    r, adapter, _, _, _ = make(cap_s=5)
    assert r.execute(mv) == "ok"
    pressed = [b for b in adapter.applied if b]
    assert pressed.index(frozenset({"EAST"})) < pressed.index(frozenset({"SOUTH"}))
    assert adapter.neutrals >= 2


def test_combo_aborts_when_focus_is_lost_between_steps():
    mv = sb.combo([Step(frozenset({"EAST"}), 0.1, 0.5), Step(frozenset({"SOUTH"}), 0.1, 0.0)], "test combo")
    r, adapter, _, _, _ = make(focused=lambda t: t < 0.3, cap_s=5)
    assert r.execute(mv) == "focus_loss"
    assert frozenset({"SOUTH"}) not in adapter.applied


def test_wait_sends_nothing_and_tap_presses_once():
    r, adapter, _, _, _ = make(cap_s=5)
    assert r.execute(sb.wait(0.3, "settle")) == "ok" and adapter.applied == []
    assert r.execute(Move("tap", frozenset({"SOUTH"}), 0.07)) == "ok"
    assert adapter.applied.count(frozenset({"SOUTH"})) >= 1


def test_a_refused_tap_tells_the_brain_to_undo_it():
    r, adapter, _, _, out = make(cap_s=5)
    out.stop("test latch")  # latched: every frame refused
    assert r.execute(Move("tap", frozenset({"SOUTH"}), 0.07)) == "refused"
    assert r.brain.undos == 1 and adapter.applied == []


def test_unmapped_buttons_are_dropped_and_counted_never_sent():
    r, adapter, _, _, _ = make(cap_s=5, mapped=frozenset({"DPAD_UP"}))
    assert r.execute(Move("move", frozenset({"DPAD_UP", "WEST"}), 0.1)) == "ok"
    assert all(b <= {"DPAD_UP"} for b in adapter.applied)
    assert r.stats.dropped_buttons["WEST"] >= 1


def test_an_invalid_move_is_never_executed():
    r, adapter, _, _, _ = make(FakeBrain(lambda c: Move("move", frozenset({"DPAD_UP"}), 9.0, "too long")), cap_s=5)
    res = r.run()
    assert res["why"].startswith("invalid_move") and adapter.applied == []


def test_brain_done_stop_and_exception_end_the_run_cleanly():
    assert make(FakeBrain(lambda c: Move("done", why="finished")), cap_s=5)[0].run()["why"] == "brain_done"
    assert make(FakeBrain(lambda c: Move("stop", why="nothing")), cap_s=5)[0].run()["why"] == "brain_stop: nothing"

    def boom(c):
        raise RuntimeError("x")

    res = make(FakeBrain(boom), cap_s=5)[0].run()
    assert res["why"].startswith("brain_stop: brain raised RuntimeError")


def test_a_read_that_raises_counts_as_a_missing_reading():
    def bad(t):
        raise OSError("gone")

    r, adapter, _, _, _ = make(gs=bad, cap_s=30)
    assert "telemetry lost" in r.run()["why"] and adapter.applied == []


# -- statistics --------------------------------------------------------------------------------------------------------
def test_alerts_count_rising_edges_and_life_is_averaged():
    seq = [0, 0, 2, 2, 0, 3, 0]
    lives = [256, 256, 128, 128, 256, 64, 256]
    s = br.RunStats()
    for a, lf in zip(seq, lives, strict=True):
        s.observe(
            sb.Context(gs=tl.GameState(0.0, stage="s00a", x=1, z=1, life=lf, max_life=256, alert=a), label="play")
        )
    out = s.summary()
    assert out["alerts"] == 2
    assert out["mean_life_frac"] == pytest.approx(sum(lives) / len(lives) / 256, abs=1e-3)
    assert out["min_life_frac"] == 0.25 and out["stages_reached"] == 1


# -- combos ------------------------------------------------------------------------------------------------------------
def test_every_shipped_combo_loads_validates_and_builds_a_brain():
    combos = load_combos(br.COMBOS)
    names = [k for k in combos if not k.startswith("_")]
    assert {"rule_only", "table_learner"} <= set(names)
    for n in names:
        brain, combo, goal = br.build(br.Config(1, n))
        assert hasattr(brain, "step") and combo["advisor"] and goal is None


def test_unknown_combo_and_bad_goal_are_refused_before_anything_live(tmp_path):
    with pytest.raises(ValueError, match="unknown combo"):
        br.build(br.Config(1, "no_such_combo"))
    bad = json.loads(br.COMBOS.read_text(encoding="utf-8"))
    bad["rule_only"]["goal"] = {"stage": 5}
    p = tmp_path / "combos.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="goal"):
        br.build(br.Config(1, "rule_only", combos_path=p))
    ok = json.loads(br.COMBOS.read_text(encoding="utf-8"))
    ok["rule_only"]["goal"] = {"stage": "s01a"}
    p.write_text(json.dumps(ok), encoding="utf-8")
    assert br.build(br.Config(1, "rule_only", combos_path=p))[2] == {"stage": "s01a"}
    # a command-line goal wins over the combo's
    assert br.build(br.Config(1, "rule_only", goal={"new_stages": 2}, combos_path=p))[2] == {"new_stages": 2}


def test_parse_args_defaults_and_goal_flags():
    c = br.parse_args(["77", "--combo", "rule_only", "--start", "save:bot a", "--cap-s", "9", "--goal-stage", "s02a"])
    assert (c.hwnd, c.combo, c.start, c.cap_s, c.goal, c.max_game_overs) == (
        77,
        "rule_only",
        "save:bot a",
        9.0,
        {"stage": "s02a"},
        3,
    )
    assert br.parse_args(["1", "--combo", "x", "--goal-new-stages", "2"]).goal == {"new_stages": 2}
    with pytest.raises(SystemExit):
        br.parse_args(["1", "--combo", "x", "--cap-s", "0"])


def test_model_uses_say_that_declared_models_are_not_loaded():
    combos = load_combos(br.COMBOS)
    uses = br.model_uses(combos["nitrogen_policy"])
    assert uses and all(u.backend == "none" and u.options["loaded"] is False for u in uses)
    none = br.model_uses(combos["rule_only"])
    assert [(u.name, u.backend) for u in none] == [("none", "none")]


def test_a_real_rule_brain_runs_in_the_loop_without_sending_when_unfocused():
    brain, _, _ = br.build(br.Config(1, "rule_only"))
    r, adapter, _, _, _ = make(brain, focused=lambda t: False, cap_s=5)
    assert r.run()["why"] == "focus_loss" and adapter.applied == []


# -- regressions from review (all SYNTHETIC) ---------------------------------------------------------------------------
def flap(t):
    """s00a -> s01a at 1 s -> back to s00a at 2 s (a stray reading, or a real return)."""
    return default_gs(t, stage="s01a" if 1.0 <= t < 2.0 else "s00a")


def test_returning_to_the_first_stage_is_not_a_new_stage_synthetic():
    assert not br.goal_reached({"new_stages": 2}, ["s01a", "s00a"], "s00a")
    assert br.goal_reached({"new_stages": 2}, ["s01a", "s02a", "s00a"], "s00a")
    assert not br.goal_reached({"stage": "s00a"}, ["s01a", "s00a"], "s00a")  # the first stage never counts
    assert not br.goal_reached({"stage_in": ["s00a"]}, ["s01a", "s00a"], "s00a")
    r, _, _, _, _ = make(gs=flap, cap_s=4.0, goal={"new_stages": 2})
    res = r.run()
    assert [(t["from"], t["to"]) for t in res["transitions"]] == [("s00a", "s01a"), ("s01a", "s00a")]
    assert res["why"] == "cap" and not res["goal_reached"] and res["outcome"] == "stopped:cap"


def test_a_goal_stop_on_entering_the_new_stage_still_counts_both_stages_synthetic():
    r, _, _, _, _ = make(gs=staged, cap_s=30, goal={"stage": "s01a"})
    res = r.run()
    assert res["goal_reached"]
    assert res["stages_seen"] == ["s00a", "s01a"] and res["stages_reached"] == 2


def test_a_tap_not_delivered_for_any_reason_is_undone_synthetic():
    r, adapter, _, _, _ = make(cap_s=5, stop=lambda t: True)
    assert r.execute(Move("tap", frozenset({"SOUTH"}), 0.07)) == "stop_file"
    assert r.brain.undos == 1
    r, adapter, _, _, _ = make(cap_s=5, focused=lambda t: False)
    assert r.execute(Move("tap", frozenset({"SOUTH"}), 0.07)) == "focus_loss"
    assert r.brain.undos == 1 and adapter.applied == []
    r, _, _, _, _ = make(cap_s=5)
    assert r.execute(Move("tap", frozenset({"SOUTH"}), 0.07)) == "ok" and r.brain.undos == 0


def test_stage_change_during_a_death_sequence_keeps_the_continue_budget_synthetic():
    g = br.StageGate()
    g.decide(default_gs(0, "s00a", x=0), "play", 1, 0.0)
    g.gate.dead_since, g.gate.dead_reads, g.gate.last_start = 5.0, 2, 4.0
    g.decide(default_gs(6, "s01a", x=0, life=0), "black", 2, 6.0)
    assert g.stage == "s01a"
    assert (g.gate.dead_since, g.gate.last_start) == (5.0, 4.0)


def test_effective_game_over_limit_is_recorded_synthetic():
    assert br.effective_game_overs(9) == br.ng.MAX_GAME_OVERS and br.effective_game_overs(1) == 1
    x = br.run_extra(br.Config(1, "rule_only", max_game_overs=9), {"advisor": "rule"}, dict(why="cap"), {})
    assert x["max_game_overs"] == 9 and x["max_game_overs_effective"] == br.ng.MAX_GAME_OVERS


def test_allow_close_defaults_off_and_is_parsed_synthetic():
    """SYNTHETIC: --allow-close is opt-in (a 'new' start kills the running game); the default Config keeps it off."""
    assert br.parse_args(["1", "--combo", "x"]).allow_close is False
    assert br.parse_args(["1", "--combo", "x", "--start", "new", "--allow-close"]).allow_close is True
