"""Deliberator tests: goal stack, move plans, reflection, replans. Synthetic supervisor only."""

import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from PIL import Image  # noqa: E402

from prrex.backends.base import Subgoal, SupervisorOutput  # noqa: E402
from prrex.supervisor.deliberation import Deliberator, Percept  # noqa: E402

MOVES = {"forward", "back", "left", "right", "confirm", "cancel", "wait"}


def plan(*subgoals, confidence=0.9):
    return SupervisorOutput(
        phase="gameplay",
        objective="the goal",
        subgoals=list(subgoals),
        explanation="because it is next",
        confidence=confidence,
        latency_ms=1.0,
        backend="fake",
    )


class FakeSupervisor:
    def __init__(self, outputs):
        self.outputs = list(outputs)
        self.calls = []

    def assess(self, rois, world_text, player_goal, history):
        self.calls.append({"rois": rois, "world": world_text, "goal": player_goal, "history": history})
        out = self.outputs.pop(0) if self.outputs else plan()
        if isinstance(out, Exception):
            raise out
        return out


def deliberator(outputs, **kw):
    kw.setdefault("known_moves", MOVES)
    kw.setdefault("min_assess_gap_s", 0)
    d = Deliberator(FakeSupervisor(outputs), **kw)
    d.note_goal("reach the door")
    return d


def test_plan_moves_are_served_in_order_and_unknown_moves_dropped():
    d = deliberator([plan(Subgoal("walk up", moves=("forward", "teleport", "confirm")))])
    d.deliberate(Percept())
    assert d.next_move(MOVES) == "forward"
    assert d.next_move(MOVES) == "confirm"  # "teleport" is not a console move: dropped at load
    assert d.next_move(MOVES) is None


def test_moves_not_on_offer_are_dropped_at_serve_time():
    d = deliberator([plan(Subgoal("walk up", moves=("forward", "left")))])
    d.deliberate(Percept())
    assert d.next_move({"left", "right"}) == "left"
    assert d.next_move(MOVES) is None


def test_reflection_replans_after_repeated_no_change():
    d = deliberator([plan(Subgoal("walk up", moves=("forward", "forward", "left")))])
    d.deliberate(Percept())
    d.note_served(d.next_move(MOVES))
    verdict = d.observe(Percept(screen_changed=False))
    assert verdict["failed"] and not d.planner.s.replan_requested
    d.note_served(d.next_move(MOVES))
    verdict = d.observe(Percept(screen_changed=False))
    assert verdict["failed"]
    assert d.planner.s.replan_requested  # two dead moves in a row: ask for a new plan
    assert d.next_move(MOVES) is None  # the rest of the dead plan is retired
    assert any(h["kind"] == "stuck" for h in d.hints())


def test_a_move_that_changes_the_screen_resets_the_failure_streak():
    d = deliberator([plan(Subgoal("walk up", moves=("forward", "forward", "forward")))])
    d.deliberate(Percept())
    d.note_served(d.next_move(MOVES))
    d.observe(Percept(screen_changed=False))
    assert d.status()["fail_streak"] == 1
    d.note_served(d.next_move(MOVES))
    d.observe(Percept(screen_changed=True))
    assert d.status()["fail_streak"] == 0
    assert not d.planner.s.replan_requested


def test_subgoal_success_advances_and_loads_the_next_plan():
    first = Subgoal("get closer", success_check="screen_changed == True", moves=("forward",))
    second = Subgoal("open it", moves=("confirm",))
    d = deliberator([plan(first, second)])
    d.deliberate(Percept())
    d.note_served(d.next_move(MOVES))
    verdict = d.observe(Percept(screen_changed=True))
    assert verdict["subgoal_done"]
    assert d.active_subgoal().text == "open it"
    assert d.next_move(MOVES) == "confirm"
    assert any(h["kind"] == "progress" for h in d.hints())


def test_subgoal_timeout_advances_without_claiming_success():
    slow = Subgoal("wait for the patrol", success_check="screen_changed == True", timeout_s=0.05, moves=("wait",))
    nxt = Subgoal("move on", moves=("forward",))
    d = deliberator([plan(slow, nxt)])
    d.deliberate(Percept())
    time.sleep(0.12)
    verdict = d.observe(Percept(screen_changed=False))
    assert not verdict["subgoal_done"]
    assert d.active_subgoal().text == "move on"
    assert any(h["kind"] == "timeout" for h in d.hints())


def test_a_changed_goal_retires_the_old_plan():
    d = deliberator([plan(Subgoal("walk up", moves=("forward",)))])
    d.deliberate(Percept())
    assert d.active_subgoal() is not None
    d.note_goal("hide instead")
    assert d.active_subgoal() is None
    assert d.want_plan()


def test_a_low_confidence_plan_is_not_applied():
    d = deliberator([plan(Subgoal("walk up", moves=("forward",)), confidence=0.2)])
    d.deliberate(Percept())
    assert d.active_subgoal() is None
    assert d.want_plan()


def test_assessment_is_throttled_even_when_a_replan_is_requested():
    backend = FakeSupervisor([plan(confidence=0.1), plan(Subgoal("walk up", moves=("forward",)))])
    d = Deliberator(backend, known_moves=MOVES, min_assess_gap_s=60.0)
    d.note_goal("reach the door")
    d.deliberate(Percept())
    assert len(backend.calls) == 1
    d.planner.s.replan_requested = True  # the world disagrees...
    assert d.deliberate(Percept()) is None  # ...but the throttle still holds: reflexes cover the wait
    assert len(backend.calls) == 1
    d._last_assess -= 120.0  # the gap elapses
    d.deliberate(Percept())
    assert len(backend.calls) == 2
    assert d.active_subgoal() is not None


def test_the_supervisor_sees_lessons_advice_audio_and_notes():
    backend = FakeSupervisor([plan(Subgoal("walk up", moves=("forward",)))])
    d = Deliberator(backend, known_moves=MOVES, min_assess_gap_s=0)
    d.note_goal("reach the door")
    d.deliberate(
        Percept(
            notes="stay off the grass",
            audio=["the output was returned to the speakers"],
            memory_advice="At a scene like this your earlier runs found: forward helped.",
            lessons=["Run toward 'reach the door' ended after 4 moves: 1 closer."],
        )
    )
    world = backend.calls[0]["world"]
    assert "stay off the grass" in world
    assert "the output was returned to the speakers" in world
    assert "earlier runs found" in world
    assert "ended after 4 moves" in world
    assert backend.calls[0]["goal"] == "reach the door"


def test_screen_change_is_measured_from_the_frames_when_not_given():
    d = deliberator([plan(Subgoal("walk up", moves=("forward",)))])
    black = Image.new("RGB", (64, 48), (0, 0, 0))
    white = Image.new("RGB", (64, 48), (255, 255, 255))
    assert d.observe(Percept(before=black, image=white))["changed"]
    assert not d.observe(Percept(before=black, image=black))["changed"]


def test_a_failing_supervisor_raises_and_applies_nothing():
    d = deliberator([OSError("server down")])
    try:
        d.deliberate(Percept())
    except OSError:
        pass
    else:
        raise AssertionError("the failure should have propagated")
    assert d.active_subgoal() is None
