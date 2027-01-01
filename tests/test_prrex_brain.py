"""PR-REX in the console's brain socket, end to end with synthetic models only.

SYNTHETIC: the supervisor and the fast brain are scripted stand-ins. These tests prove the
socket, the two-speed serving, reflection-driven replans, takeback, the audio cues, the
directive and hints foundations, and the learning write-back round-trip. Live play, real
model quality and speed are not claimed here or anywhere else in this file.
"""

import json
import sys
import threading
import time
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "scripts"), str(HERE / "cradle_support")]
import ai_player  # noqa: E402
import bot_memory  # noqa: E402
import prrex_brain  # noqa: E402

from aether.control.adapters import DryRunAdapter  # noqa: E402
from aether.control.governor import Governor  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402
from aether.control.motor import MotorModel  # noqa: E402
from aether.control.policy import GovernorConfig  # noqa: E402
from aether.control.safety import KillSwitch  # noqa: E402
from prrex.backends.base import Subgoal, SupervisorOutput  # noqa: E402
from prrex.supervisor.lessons import LessonStore  # noqa: E402

FACTS = {"goal": "reach the dock", "route": "", "notes": "", "player": "", "effect": "", "radar_note": ""}
OFFERED = list(ai_player.MOVES)


def frame(value):
    return Image.new("RGB", (64, 48), (value, value, value))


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
    def __init__(self, outputs, block=None):
        self.outputs = list(outputs)
        self.calls = []
        self.block = block  # an Event assess() waits on, for takeback tests

    def assess(self, rois, world_text, player_goal, history):
        self.calls.append({"rois": rois, "world": world_text, "goal": player_goal})
        if self.block is not None:
            self.block.wait(10)
        out = self.outputs.pop(0) if self.outputs else plan()
        if isinstance(out, Exception):
            raise out
        return out


class FakeFast:
    """The built-in brain's stand-in: answers at once, records what it was asked."""

    def __init__(self, move="wait"):
        self.move = move
        self.prompts = []

    def decide(self, pictures, prompt, moves):
        self.prompts.append(prompt)
        return {"move": self.move, "progress": "unknown", "see": "a corridor"}


def make_brain(tmp_path, supervisor=None, fast=None, **kw):
    kw.setdefault("lessons", LessonStore(tmp_path / "learned" / "prrex-lessons.jsonl"))
    kw.setdefault("runs_root", tmp_path / "runs")
    kw.setdefault("wait_s", 3.0)
    kw.setdefault("assess_gap_s", 0.0)
    return prrex_brain.PrrexBrain(lambda: dict(FACTS), built_in=fast, supervisor=supervisor, **kw)


def governor(tmp_path):
    return Governor(GovernorConfig(), MotorModel(seed=1), DryRunAdapter(), IntentLog(tmp_path / "s.jsonl"),
                    KillSwitch(), lambda: True)  # fmt: skip


def until(condition, seconds=15):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.005)


# -- the socket -----------------------------------------------------------------


def test_every_move_has_words_and_prrex_is_in_the_tree():
    assert set(prrex_brain.WORDS) == set(ai_player.MOVES)
    assert prrex_brain.places()


def test_planned_moves_are_served_and_the_fast_layer_fills_the_gaps(tmp_path):
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward", "confirm")))])
    fast = FakeFast()
    brain = make_brain(tmp_path, supervisor=sup, fast=fast)
    assert brain.decide([frame(10)], "prompt", OFFERED)["move"] == "wait"  # no plan yet: reflex plays
    until(lambda: brain.deliberator.active_subgoal() is not None)
    assert brain.decide([frame(20)], "prompt", OFFERED)["move"] == "forward"
    assert brain.decide([frame(30)], "prompt", OFFERED)["move"] == "confirm"
    assert len(fast.prompts) == 1  # the fast layer was asked once, before the plan existed
    brain.stop()


def test_the_fast_layers_answer_passes_through_and_a_bad_one_is_refused(tmp_path):
    brain = make_brain(tmp_path, supervisor=FakeSupervisor([]), fast=FakeFast("left"))
    reply = brain.decide([frame(10)], "prompt", OFFERED)
    assert reply["move"] == "left" and reply["see"] == "a corridor"
    brain = make_brain(tmp_path, supervisor=FakeSupervisor([]), fast=FakeFast("fly"))
    with pytest.raises(ValueError, match="not on offer"):
        brain.decide([frame(10)], "prompt", OFFERED)


def test_with_no_models_at_all_the_game_is_handed_back(tmp_path, monkeypatch):
    monkeypatch.setenv("AETHER_MODEL_SERVER", "http://127.0.0.1:9/v1")  # nothing listens there
    monkeypatch.delenv("AETHER_PRREX_SUPERVISOR", raising=False)
    brain = make_brain(tmp_path, supervisor=None, fast=None, wait_s=0.3)
    with pytest.raises(OSError, match="no plan and no built-in brain"):
        brain.decide([frame(10)], "prompt", OFFERED)


def test_end_to_end_through_the_governor(tmp_path):
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward", "forward", "forward")))])
    brain = make_brain(tmp_path, supervisor=sup, fast=FakeFast())
    gov = governor(tmp_path)
    frames = iter(range(0, 250, 25))
    player = ai_player.AIPlayer(gov, lambda: frame(next(frames, 240)), brain.decide)  # a world that answers moves
    player.cancel = brain.cancel
    player.start()

    def drive():  # the console's loop calls poll() and then ticks the Governor so the motor can finish the move
        player.poll()
        gov.tick()
        return gov.stats["allowed"] >= 2 or not player.playing

    until(drive)
    player.stop()
    assert player.error == ""
    assert player.moves_made >= 2
    assert gov.stats["allowed"] >= 2  # planned moves reached the pad through the Governor
    assert gov.stats["denied"] == 0  # and nothing the brain emitted was refused


def test_takeback_while_the_supervisor_thinks_discards_its_plan(tmp_path):
    gate = threading.Event()
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward",)))], block=gate)
    brain = make_brain(tmp_path, supervisor=sup, fast=None)
    outcome = {}

    def work():
        try:
            outcome["reply"] = brain.decide([frame(10)], "prompt", OFFERED)
        except OSError as err:
            outcome["error"] = str(err)

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    until(lambda: len(sup.calls) == 1)  # the supervisor is thinking
    brain.cancel()  # the player takes the game back mid-thought
    gate.set()  # the supervisor answers anyway
    worker.join(10)
    assert "reply" not in outcome and "dropped" in outcome.get("error", "")
    until(lambda: not (brain._delib_thread and brain._delib_thread.is_alive()))
    assert brain.deliberator.active_subgoal() is None  # the stale plan was discarded, not applied


def test_a_stuck_sequence_makes_the_brain_ask_for_a_new_plan(tmp_path):
    sup = FakeSupervisor(
        [
            plan(Subgoal("push on", moves=("forward", "forward", "forward"))),
            plan(Subgoal("try the side", moves=("left",))),
        ]
    )
    brain = make_brain(tmp_path, supervisor=sup, fast=None)
    same = frame(40)
    assert brain.decide([same], "prompt", OFFERED)["move"] == "forward"  # waits for, then serves, the plan
    assert brain.decide([same, same], "prompt", OFFERED)["move"] == "forward"  # one dead move: plan survives
    reply = brain.decide([same, same], "prompt", OFFERED)  # second dead move: replan, serve the new plan
    assert reply["move"] == "left"
    assert len(sup.calls) == 2
    brain.stop()


# -- ears, directive, hints --------------------------------------------------------


def test_audio_guard_events_reach_the_planner_as_cues(tmp_path):
    watch = SimpleNamespace(
        events=deque(
            [
                ("audio_returned", {"side": "output", "taken_by": "the controller", "returned_to": "the speakers"}),
            ]
        )
    )
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward",)))])
    brain = make_brain(tmp_path, supervisor=sup, fast=FakeFast(), audio=watch)
    brain.decide([frame(10)], "prompt", OFFERED)
    until(lambda: len(sup.calls) == 1)
    assert "sound default was taken by the controller" in sup.calls[0]["world"]
    brain.decide([frame(20)], "prompt", OFFERED)  # drained: the same cue is not reported twice
    assert all("sound default" not in call["world"] for call in sup.calls[1:])
    brain.stop()


def test_audio_events_handed_in_by_the_console_reach_the_planner(tmp_path):
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward",)))])
    brain = make_brain(tmp_path, supervisor=sup, fast=FakeFast())
    brain.note_audio(
        "audio_returned", {"side": "microphone", "taken_by": "the controller", "returned_to": "the headset"}
    )
    brain.decide([frame(10)], "prompt", OFFERED)
    until(lambda: len(sup.calls) == 1)
    assert "microphone sound default was taken by the controller" in sup.calls[0]["world"]
    brain.stop()


def test_the_players_directive_wins_over_the_console_goal(tmp_path):
    sup = FakeSupervisor([plan(Subgoal("stay low", moves=("crouch",)))])
    brain = make_brain(tmp_path, supervisor=sup, fast=FakeFast())
    brain.directive("hide in the grass")
    brain.decide([frame(10)], "prompt", OFFERED)
    until(lambda: len(sup.calls) == 1)
    assert sup.calls[0]["goal"] == "hide in the grass"
    brain.directive("")
    brain.stop()


def test_hints_are_structured_and_come_from_what_was_observed(tmp_path):
    sup = FakeSupervisor([plan(Subgoal("walk up", moves=("forward",)))])
    brain = make_brain(tmp_path, supervisor=sup, fast=FakeFast())
    brain.decide([frame(10)], "prompt", OFFERED)
    until(lambda: brain.deliberator.active_subgoal() is not None)
    hints = brain.hints()
    assert hints and all({"kind", "text", "why", "confidence"} <= set(h) for h in hints)
    assert any(h["kind"] == "plan" and "walk up" in h["text"] for h in hints)
    brain.stop()


# -- learning write-back -----------------------------------------------------------


def write_run(runs_root, name, goal="Reach the dock"):
    folder = runs_root / name
    folder.mkdir(parents=True)
    rows = [
        {"kind": "start", "goal": goal, "note": ""},
        {"kind": "step", "screen": "00000.jpg", "intent": "forward", "progress": "unknown", "see": "a corridor"},
        {"kind": "delta", "intent": "forward", "screen_changed": True},
        {"kind": "step", "screen": "00001.jpg", "intent": "forward", "progress": "closer", "see": "nearer"},
        {"kind": "delta", "intent": "forward", "screen_changed": False},
        {"kind": "step", "screen": "00002.jpg", "intent": "left", "progress": "same", "see": "a wall"},
        {"kind": "end", "reason": "the player took over", "moves": 3},
    ]
    (folder / "steps.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    for number, screen in enumerate(("00000.jpg", "00001.jpg", "00002.jpg")):
        image = frame(40 + number * 30)
        draw = ImageDraw.Draw(image)
        draw.rectangle((5 + number * 8, 10, 30 + number * 8, 30), fill=220)  # not flat: memory keeps only real scenes
        image.save(folder / screen)
    return folder


def test_a_lesson_from_run_a_is_loaded_before_run_bs_first_move(tmp_path):
    runs = tmp_path / "runs"
    write_run(runs, "run-a")
    store = LessonStore(tmp_path / "learned" / "prrex-lessons.jsonl")
    memory = bot_memory.Memory(tmp_path / "learned" / "bot-mgs.jsonl")
    first = make_brain(
        tmp_path, supervisor=FakeSupervisor([]), fast=FakeFast(), lessons=store, runs_root=runs, memory=memory
    )
    first.cancel()  # a grant ending is what folds finished runs back in
    until(lambda: store.has("run-a"))
    until(lambda: memory.rows >= 1)  # the run's judged moves became memory records
    second = make_brain(
        tmp_path, supervisor=FakeSupervisor([]), fast=FakeFast("wait"), lessons=store, runs_root=runs, memory=memory
    )
    second.decide([frame(10)], "prompt", OFFERED)  # run B's first look loads run A's lesson
    assert any("Reach the dock" in lesson for lesson in second._loaded_lessons)
    assert any("Lesson from an earlier run" in prompt for prompt in second.built_in.prompts)
    assert any(h["kind"] == "lesson" for h in second.hints())
    second.stop()


def test_an_unfinished_run_is_not_distilled(tmp_path):
    runs = tmp_path / "runs"
    folder = runs / "run-open"
    folder.mkdir(parents=True)
    (folder / "steps.jsonl").write_text(json.dumps({"kind": "start", "goal": "g"}) + "\n", encoding="utf-8")
    store = LessonStore(tmp_path / "learned" / "prrex-lessons.jsonl")
    brain = make_brain(tmp_path, supervisor=FakeSupervisor([]), fast=FakeFast(), lessons=store, runs_root=runs)
    brain.cancel()
    time.sleep(0.5)  # distillation had its chance
    assert not store.has("run-open")
    brain.stop()
