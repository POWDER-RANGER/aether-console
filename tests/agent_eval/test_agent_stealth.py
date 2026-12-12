"""SYNTHETIC tests for stealth movement, patrol-timing waits, typed directives and the console-to-bot link.
Nothing here is the real game: states are built by hand, the loop runs on fakes."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import agent_core as ac  # noqa: E402
import botlink  # noqa: E402
import directives as dv  # noqa: E402
import learn_directives as ld  # noqa: E402
from agent_loop import Loop  # noqa: E402

LEFT, UP = "DPAD_LEFT", "DPAD_UP"


def st(scene="play", motion=0.05, cones=(), wide=(), dt=0.4):
    return ac.WorldState(scene, motion, False, frozenset(cones), wide=frozenset(wide) | frozenset(cones), dt=dt)


def agent(policy=None, **kw):
    goals = (ac.Goal("Approach rail", UP, need_s=4.0), ac.Goal("Next", LEFT, need_s=2.0))
    return ac.Agent(goals, policy=policy, **kw)


# ---------------------------------------------------------------- stance


def test_a_cone_nearby_makes_snake_crouch_before_moving_and_a_clear_stretch_makes_him_stand():
    a = agent()
    d = a.step(st(cones={LEFT}))
    assert (d.kind, d.action, d.tag) == ("tap", "SOUTH", "stance") and a.crouched
    d = a.step(st(cones={LEFT}))  # crouched now: moves, goal lane is free
    assert d.kind == "move" and d.action == UP
    for _ in range(ac.STAND_AFTER):
        d = a.step(st())
    assert d.tag == "stance" and not a.crouched  # stands after a clear run, and then runs
    assert a.step(st()).kind == "move"


def test_a_stance_tap_is_never_counted_as_goal_progress():
    a = agent()
    a.step(st(cones={LEFT}))
    a.step(st(cones={LEFT}))
    assert a.index == 0 and a.progress == 0.0


def test_the_learned_policy_crouches_on_a_step_even_with_no_cone_in_view():
    a = agent(policy={"steps": {"Approach rail": {"stance": "crouch"}}})
    d = a.step(st())
    assert d.tag == "stance" and a.crouched


def test_sneak_and_run_directives_override_the_plan():
    a = agent()
    a.apply(dv.parse("sneak"))
    assert a.step(st()).tag == "stance" and a.crouched
    a = agent()
    a.apply(dv.parse("run"))
    assert a.step(st(cones={LEFT})).kind == "move" and not a.crouched


def test_respawn_resets_the_assumed_stance():
    a = agent()
    a.crouched = True
    a.pending = ac.Decision("tap", "START", 0.1, "x", "respawn")
    a.step(st("dock_spawn"))
    assert not a.crouched and a.index == 0


# ---------------------------------------------------------------- patrol timing


def test_a_cone_on_the_goal_lane_is_waited_out_briefly_when_a_patrol_was_seen_there_then_evaded():
    a = agent(policy={"steps": {"Approach rail": {"wait_s": 1.0, "stance": "crouch"}}})
    a.step(st(cones={UP}))  # crouch first
    kinds = []
    for _ in range(8):
        d = a.step(st(cones={UP}))
        kinds.append((d.kind, d.tag))
        if d.kind != "wait":
            break
    waits = [k for k in kinds if k == ("wait", "patrol")]
    assert 1 <= len(waits) * ac.WAIT_STEP_S <= ac.WAIT_CAP_S + 1e-9
    assert kinds[-1][0] == "move"  # budget spent: sidestep, never a long stall


def test_without_a_learned_patrol_a_watched_lane_is_evaded_at_once():
    a = agent()
    a.step(st(cones={UP}))
    assert a.step(st(cones={UP})).kind == "move"


def test_wait_budget_resets_on_a_new_life():
    a = agent(policy={"steps": {"Approach rail": {"wait_s": 2.0}}})
    a.waited[0] = 2.4
    a.pending = ac.Decision("tap", "START", 0.1, "x", "respawn")
    a.step(st("dock_spawn"))
    assert not a.waited


# ---------------------------------------------------------------- typed directives


def test_directive_parsing():
    assert [d.kind for d in dv.parse("sneak and wait 3 then avoid left")] == ["stance", "wait", "avoid"]
    assert dv.parse("wait 99")[0].value == dv.MAX_WAIT_S
    assert dv.parse("wait")[0].value == dv.DEFAULT_WAIT_S
    assert dv.parse("skip takedown")[0] == dv.Directive("takedown", False, "Leaving the sneezing guard alone.")
    note = dv.parse("do a barrel roll")
    assert len(note) == 1 and note[0].kind == "note" and "no command matched" in note[0].ack
    assert dv.parse("") == []


def test_player_wait_is_short_purposeful_and_ends():
    a = agent(stealth=False)
    a.apply(dv.parse("wait 1"))
    kinds = [a.step(st()).kind for _ in range(5)]
    assert kinds[:2] == ["wait", "wait"] and kinds[-1] == "move" and a.wait_left == 0.0


def test_pause_holds_until_go_but_a_hunt_is_never_ignored():
    a = agent(stealth=False)
    a.apply(dv.parse("pause"))
    assert a.step(st()).kind == "wait"
    assert a.step(st("alert", cones={LEFT})).kind == "move"  # hunted: hide, do not wait
    a.apply(dv.parse("go"))
    assert a.step(st()).kind == "move"


def test_avoid_lane_is_per_step_and_clearable():
    a = agent(stealth=False)
    a.apply(dv.parse("avoid up"))
    assert a.step(st()).action != UP  # the goal lane is treated as watched: evade
    a2 = agent(stealth=False)
    a2.apply(dv.parse("avoid up clear"))
    assert a2.step(st()).action == UP


def test_stop_and_skip_takedown():
    a = agent()
    a.apply(dv.parse("stop"))
    assert a.step(st()).kind == "stop"
    goals, at = ac.insert_takedown((ac.Goal("a", UP), ac.Goal("b", UP)), "a")
    b = ac.Agent(goals, stealth=False)
    b.apply(dv.parse("skip takedown"))
    b.index = at
    b.step(st())
    assert b.takedown_result == "skipped"


def test_takedown_creeps_up_crouched_and_stands_to_choke():
    goals, at = ac.insert_takedown((ac.Goal("a", UP), ac.Goal("b", UP)), "a")
    a = ac.Agent(goals)
    a.index = at
    g = (160, 70, 300, 24, 30)  # a guard straight ahead, out of reach
    d = a.step(ac.WorldState("play", 0.0, False, frozenset(), guards=(g,)))
    assert (d.tag, a.crouched) == ("stance", True)
    near = (160, 100, 300, 24, 30)
    d = a.step(ac.WorldState("play", 0.05, False, frozenset(), guards=(near,)))
    assert d.tag == "stance" and not a.crouched  # stands up to choke
    d = a.step(ac.WorldState("play", 0.05, False, frozenset(), guards=(near,)))
    assert d.action == "EAST" and d.expect == "takedown"


# ---------------------------------------------------------------- loop wait + link


def test_loop_sleeps_for_a_wait_and_resets_idle():
    slept = []

    class A:
        wants_guards = False
        index = 0
        phase = "route"
        score = 0.0

        def __init__(self):
            self.n = 0

        def step(self, s):
            self.n += 1
            return (
                ac.Decision("wait", None, 0.4, "patrol", "none", "patrol")
                if self.n < 3
                else ac.Decision("stop", None, 0, "done", "none")
            )

    import test_agent_core as core
    from mgs_dock_brain import scene_motion

    loop = Loop(
        A(),
        next_frame=lambda: core.frame(),
        hold=None,
        restart=None,
        classify=lambda im: {"label": "play", "mean": 40.0, "pale": 0.0},
        motion=scene_motion,
        watch=lambda: None,
        clock=lambda: 0.0,
        sleep=slept.append,
    )
    loop.run(core.frame())
    assert slept == [0.4, 0.4] and loop.idle_s == 0.0


def test_botlink_owner_inbox_and_status(tmp_path):
    link = botlink.BotLink(tmp_path)
    assert link.owner() == botlink.PLAYER  # starts with the player
    link.set_owner(botlink.BOT)
    assert botlink.BotLink(tmp_path).owner() == botlink.BOT
    (tmp_path / "owner.txt").write_text("garbage")
    assert link.owner() == botlink.PLAYER  # unreadable means the player drives
    link.post("sneak")
    link.post("wait 2")
    reader = botlink.BotLink(tmp_path)
    assert [m["text"] for m in reader.read_new()] == ["sneak", "wait 2"]
    assert reader.read_new() == []
    link.post("go")
    assert [m["text"] for m in reader.read_new()] == ["go"]
    with (tmp_path / "inbox.jsonl").open("a") as f:
        f.write('{"text": "half')  # no newline yet
    assert reader.read_new() == []
    link.write_status(line="step 3")
    assert reader.status()["line"] == "step 3"


# ---------------------------------------------------------------- learned directives


def test_learn_directives_from_a_log(tmp_path):
    def row(t, **kw):
        base = dict(
            kind="decision",
            phase="route",
            scene="play",
            cones=[],
            guards=[],
            decision="move",
            action=UP,
            reason="Step A",
        )
        base.update(kw, t=t)
        return json.dumps({"kind": "brain", "line": json.dumps(base)})

    lines = [row(0, step=0)]
    for t0 in (1.0, 5.0):  # two short watched episodes on step 0
        lines += [row(t0, step=0, reason="goal lane watched", cones=[UP]), row(t0 + 1.0, step=0)]
    lines += [row(9.0, step=0, scene="alert", reason="alert: x", guards=[[100, 40, 200]])]
    f = tmp_path / "a_agent_attempt01.jsonl"
    f.write_text("\n".join(lines), encoding="utf-8")
    out = ld.directives(ld.learn([f]), failures=[[0, UP, -5.0]])
    d = out["Step A"]
    assert d["watched_episodes"] == 2 and d["wait_s"] == 1.0 and d["stance"] == "crouch"
    assert d["alerts"] == 1 and d["alert_guard_px"] == [100, 40]
