"""SYNTHETIC tests for the live control loop (agent_loop.Loop) with fake frames, holds and clock.

Passing these says the loop wires the agent to the safety cues the way it is written to: STOP and focus end the
run before any output, an alert never shortens an evasion, a no-input cutscene is capped, Game Over restarts the
route a bounded number of times, and Snake paces at the lift. It says nothing about the real game.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import agent_core as ac  # noqa: E402
import test_agent_core as core  # noqa: E402
from agent_loop import Loop  # noqa: E402
from mgs_dock_brain import scene_motion  # noqa: E402


class Rig:
    """Fake world: a clock, a frame source whose picture moves while a direction was held, and a hold recorder."""

    def __init__(self, goals, labels=None, hold_result=None, stop_after=None, **loop_kw):
        self.t = 0.0
        self.shift = 0
        self.holds = []
        self.labels = labels or (lambda i: "play")
        self.i = 0
        self.stop_after = stop_after
        self.hold_result = hold_result or (lambda action, max_s: ("cap", max_s))
        self.restarts = 0
        self.events = []
        self.frames_left = 10_000
        self.agent = ac.Agent(goals, hold_s=0.4, stealth=False)

        def classify(im):
            return {"label": self.labels(self.i), "mean": 40.0, "pale": 0.0}

        self.loop = Loop(
            self.agent,
            next_frame=self.next_frame,
            hold=self.hold,
            restart=self.restart,
            classify=classify,
            motion=scene_motion,
            watch=self.watch,
            clock=lambda: self.t,
            log=lambda kind, **kw: self.events.append((kind, kw)),
            **loop_kw,
        )

    def watch(self):
        if self.stop_after is not None and len(self.holds) >= self.stop_after:
            return "stop_file"
        return None

    def next_frame(self):
        self.t += 0.25
        self.i += 1
        self.frames_left -= 1
        return None if self.frames_left < 0 else core.frame(shift=self.shift)

    def hold(self, action, max_s, release_on_cut, alert_abort, reason):
        why, held = self.hold_result(action, max_s)
        self.holds.append(
            dict(action=action, max_s=max_s, cut=release_on_cut, alert_abort=alert_abort, why=why, reason=reason)
        )
        self.t += held
        if why not in ("abort:stop", "abort:focus"):
            self.shift += 14  # the picture moves while Snake walks
        return why, held

    def restart(self):
        self.restarts += 1
        return True

    def run(self):
        return self.loop.run(core.frame())


def test_stop_file_ends_the_run_before_any_output():
    rig = Rig((ac.Goal("left", "DPAD_LEFT"),), stop_after=0)
    assert rig.run() == "stop_file" and rig.holds == []


def test_stop_or_focus_loss_during_a_hold_ends_the_run():
    for why, end in (("abort:stop", "stop_file"), ("abort:focus", "focus_loss")):
        rig = Rig((ac.Goal("left", "DPAD_LEFT"),), hold_result=lambda a, m, w=why: (w, 0.05))
        assert rig.run() == end and len(rig.holds) == 1


def test_route_goals_are_walked_then_snake_paces_at_the_lift_and_never_idles():
    goals = (ac.Goal("left", "DPAD_LEFT", need_s=0.8), ac.Goal("up", "DPAD_UP", need_s=0.4))
    rig = Rig(goals, stop_after=14)
    assert rig.run() == "stop_file"
    actions = [h["action"] for h in rig.holds]
    assert actions[:2] == ["DPAD_LEFT"] * 2 and actions[2] == "DPAD_UP"
    assert rig.agent.phase == "lift" and set(actions[3:]) <= {"DPAD_UP", "DPAD_DOWN"}
    assert len(actions) == 14 and rig.loop.idle_total_s == 0.0  # every step pressed something


def test_an_alert_does_not_cut_an_evasion_short_but_does_hand_back_a_goal_move():
    rig = Rig(
        (ac.Goal("cross", "DPAD_RIGHT", need_s=5.0),), labels=lambda i: "alert" if i == 2 else "play", stop_after=4
    )
    rig.run()
    goal_moves = [h for h in rig.holds if h["reason"] == "cross"]
    assert goal_moves and all(h["alert_abort"] is True for h in goal_moves)  # released on an alert: agent answers it
    evasions = [h for h in rig.holds if h["reason"].startswith("alert")]
    assert evasions and all(h["alert_abort"] is False for h in evasions)


def test_a_cutscene_with_no_skip_key_is_capped_not_waited_out():
    rig = Rig((ac.Goal("left", "DPAD_LEFT"),), labels=lambda i: "no_radar", max_idle_s=2.0)
    why = rig.run()
    assert "held the game" in why and rig.holds == []  # nothing was pressed, and it did not wait for ever
    assert rig.loop.idle_total_s > 2.0


def test_game_over_restarts_the_route_and_is_limited():
    labels = lambda i: "continue" if i % 3 == 0 else "play"  # noqa: E731
    rig = Rig((ac.Goal("left", "DPAD_LEFT", need_s=9),), labels=labels, max_game_overs=2, stop_after=40)
    why = rig.run()
    assert rig.restarts == 2 and "game over limit" in why


def test_a_failed_respawn_ends_the_run():
    rig = Rig((ac.Goal("left", "DPAD_LEFT"),), labels=lambda i: "continue")
    rig.restart = lambda: False
    rig.loop.restart = rig.restart
    assert rig.run() == "no respawn after Continue"


def test_new_scene_candidate_is_logged_and_ends_the_run_after_the_tail():
    class Seen:
        def step(self, t, m):
            return 1.0 if t >= 1.0 else None

    rig = Rig((ac.Goal("left", "DPAD_LEFT", need_s=99),), progress=Seen(), tail_s=1.0)
    assert rig.run() == "new_scene_candidate"
    assert rig.loop.candidate == 1.0 and any(k == "new_scene_candidate" for k, _ in rig.events)


def test_the_loop_ends_when_frames_stop_arriving():
    rig = Rig((ac.Goal("left", "DPAD_LEFT"),))
    rig.frames_left = 3
    assert rig.run() == "no frames from the game window"
