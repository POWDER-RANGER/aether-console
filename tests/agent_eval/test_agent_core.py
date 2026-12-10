"""SYNTHETIC tests for the perceive-decide-act core.

Frames are drawn here: flat grey pictures with a blue radar cone painted where the radar sits, and blocks
moved in the play area to make motion. Scene labels come from a stub classifier, because the real labels
need real game frames. Cone detection and motion use the real code. Passing these says the decisions,
the checks and the scoring behave as written; it says nothing about how they do on live game frames.
"""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import agent_core as ac  # noqa: E402
from mgs_dock_brain import ROUTE, scene_motion  # noqa: E402

CONE = (20, 90, 140)  # passes the radar cone colour test


def frame(shift=0, cone=None, big=False):
    """SYNTHETIC 320x240 frame. `shift` moves a block in the play area; `cone` paints a vision cone on the
    radar on one side of Snake; `big` repaints the whole play area (a camera cut)."""
    a = np.full((240, 320, 3), 90, np.uint8)
    if big:
        a[60:200, 50:240] = (200, 180, 40)
    x = 80 + shift
    a[100:140, x : x + 30] = 230
    cx, cy = 234 + 35, 16 + 26  # Snake at the radar centre
    if cone == "DPAD_RIGHT":
        a[cy - 4 : cy + 5, cx + 10 : cx + 21] = CONE
    elif cone == "DPAD_LEFT":
        a[cy - 4 : cy + 5, cx - 20 : cx - 9] = CONE
    elif cone == "DPAD_UP":
        a[cy - 20 : cy - 9, cx - 4 : cx + 5] = CONE
    elif cone == "DPAD_DOWN":
        a[cy + 10 : cy + 21, cx - 4 : cx + 5] = CONE
    return Image.fromarray(a)


def state(scene="play", motion=0.0, cones=()):
    return ac.WorldState(scene, motion, motion >= ac.CUT_MOTION, frozenset(cones))


def agent(*goals, **kw):
    return ac.Agent(goals or (ac.Goal("walk left", "DPAD_LEFT"),), **kw)


# ---------------------------------------------------------------- perception


@pytest.mark.parametrize("side", list(ac.DIRV))
def test_cone_is_found_on_the_side_it_was_painted(side):
    assert ac.cone_directions(frame(cone=side)) == {side}


def test_no_cone_on_a_plain_radar():
    assert ac.cone_directions(frame()) == frozenset()


def test_perceive_measures_motion_and_cuts_from_real_frames():
    stub = lambda im: {"label": "play"}  # noqa: E731
    still = ac.perceive(frame(), frame(), stub, scene_motion)
    moved = ac.perceive(frame(shift=12), frame(), stub, scene_motion)
    cut = ac.perceive(frame(big=True), frame(), stub, scene_motion)
    assert still.motion == 0.0 and not still.cut
    assert moved.motion >= ac.MOVE_MOTION and not moved.cut
    assert cut.cut


def test_cones_are_only_read_when_the_radar_is_up():
    stub = lambda im: {"label": "no_radar"}  # noqa: E731
    assert ac.perceive(frame(cone="DPAD_RIGHT"), None, stub, scene_motion).cones == frozenset()


# ---------------------------------------------------------------- decide and verify


def test_goal_moves_then_advances_when_the_next_frame_shows_movement():
    a = agent(ac.Goal("left", "DPAD_LEFT"), ac.Goal("up", "DPAD_UP"))
    d = a.step(state())
    assert (d.kind, d.action, d.expect) == ("move", "DPAD_LEFT", "moved")
    d = a.step(state(motion=0.02))
    assert a.index == 1 and d.action == "DPAD_UP"
    assert a.log[-1]["outcome"] == "progress" and a.log[-1]["sent"] == "DPAD_LEFT"


def test_blocked_goal_gets_a_sidestep_not_a_wait_then_the_goal_again():
    a = agent(ac.Goal("up", "DPAD_UP"))
    a.step(state())
    a.step(state())  # no motion: blocked once
    d = a.step(state())  # blocked twice: detour
    assert d.kind == "move" and d.action in ("DPAD_LEFT", "DPAD_RIGHT") and d.expect == "evade"
    d = a.step(state(motion=0.02))  # the sidestep moved Snake
    assert d.action == "DPAD_UP" and a.blocked == 0


def test_watched_lane_is_never_entered_and_never_waited_out():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True))
    d = a.step(state(cones={"DPAD_RIGHT", "DPAD_UP"}))
    assert d.kind == "move" and d.action == "DPAD_DOWN"


def test_unexposed_goal_ignores_cones_for_its_own_lane():
    a = agent(ac.Goal("cross", "DPAD_RIGHT"))
    assert a.step(state(cones={"DPAD_RIGHT"})).action == "DPAD_RIGHT"


def test_alert_breaks_line_of_sight_away_from_the_cone():
    a = agent(ac.Goal("cross", "DPAD_RIGHT"))
    d = a.step(state("alert", cones={"DPAD_UP"}))
    assert d.action == "DPAD_DOWN" and d.expect == "evade"


def test_evasion_budget_stops_the_agent_instead_of_looping():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True), max_evasions=3)
    kinds = [a.step(state(motion=0.02, cones={"DPAD_RIGHT"})).kind for _ in range(5)]
    assert kinds[:3] == ["move"] * 3 and kinds[3] == "stop"
    assert "evasion budget" in a.stopped


def test_every_lane_watched_is_a_stop_not_a_wait():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True))
    d = a.step(state(cones=set(ac.DIRV)))
    assert d.kind == "stop" and "every lane" in d.reason


def test_game_over_scores_the_move_taps_start_and_respawn_restarts_the_route():
    a = agent(ac.Goal("left", "DPAD_LEFT"), ac.Goal("up", "DPAD_UP"))
    a.step(state())
    a.step(state(motion=0.02))  # now on "up"
    d = a.step(state("continue"))
    assert (d.kind, d.action) == ("tap", "START")
    assert a.log[-1]["outcome"] == "game_over" and a.bad_moves[1]["DPAD_UP"] < 0
    a.step(state("dock_spawn"))
    assert a.index == 0 and a.score < 0


def test_a_move_that_drew_an_alert_is_tried_last_at_that_step():
    a = agent(ac.Goal("cross", "DPAD_UP", exposed=True))
    a.remember([(0, "DPAD_LEFT", ac.SCORES["alert"])])
    d = a.step(state(cones={"DPAD_UP"}))
    assert d.action == "DPAD_RIGHT"
    b = agent(ac.Goal("cross", "DPAD_UP", exposed=True))
    b.remember(a.failures())
    assert b.step(state(cones={"DPAD_UP"})).action == "DPAD_RIGHT"


def test_sidestep_into_a_wall_is_not_repeated():
    a = agent(ac.Goal("cross", "DPAD_UP", exposed=True))
    first = a.step(state(cones={"DPAD_UP"})).action
    second = a.step(state(cones={"DPAD_UP"})).action  # no motion: that sidestep hit a wall
    assert second != first


def test_cutscene_and_codec_are_skipped_never_watched():
    a = agent()
    d = a.step(state("no_radar"))
    assert d.kind == "skip" and d.action is None and "no verified skip key" in d.reason
    b = agent(skip_action="START")
    d = b.step(state("black"))
    assert (d.kind, d.action) == ("skip", "START") and d.hold_s <= 0.1
    assert b.pending is None


def test_crawl_keeps_going_until_the_camera_cuts():
    a = agent(ac.Goal("crawl through pipe", "DPAD_UP", exit="cut", max_s=14))
    d = a.step(state())
    assert d.expect == "cut" and d.hold_s == 14
    a.step(state(motion=0.02))
    assert a.index == 0
    a.step(state(motion=0.5))
    assert a.index == 1


def test_route_goals_take_exit_cues_from_the_reviewed_route():
    goals = ac.goals_from_route(ROUTE)
    by = {g.name: g for g in goals}
    assert by["crawl through pipe"].exit == "cut"
    assert by["crouch"].exit == "done"
    assert by["cross entry passage"].exit == "moved"
    assert by["approach east aisle"].exposed
    assert all(g.max_s <= 14 for g in goals)


def test_unknown_scene_stops():
    assert agent().step(state("menu")).kind == "stop"


def test_replay_over_synthetic_frames_never_waits():
    labels = iter(["play"] * 3 + ["alert"] + ["play"] * 2 + ["no_radar"] + ["play"] * 2)
    stub = lambda im: {"label": next(labels)}  # noqa: E731
    frames = [
        frame(),
        frame(shift=10),
        frame(shift=10, cone="DPAD_UP"),
        frame(shift=20, cone="DPAD_UP"),
        frame(shift=30),
        frame(shift=40),
        frame(big=True),
        frame(shift=50),
        frame(shift=60),
    ]
    a = ac.Agent(ac.goals_from_route(ROUTE), skip_action="START")
    out = ac.replay(frames, a, stub, scene_motion)
    kinds = {d.kind for _, d in out}
    assert kinds <= {"move", "tap", "skip"}
    assert out[3][1].expect == "evade" and out[3][1].action != "DPAD_UP"
    assert a.index >= 2 and all("sent" in e for e in a.log)


# ---------------------------------------------------------------- replay entry point


def test_replay_tool_reads_a_frame_folder_and_logs_outside_the_repo():
    import json
    import tempfile

    import replay_frames

    work = Path(tempfile.mkdtemp())
    for i, f in enumerate([frame(), frame(shift=10), frame(shift=20, cone="DPAD_RIGHT")]):
        f.save(work / f"{i:03d}.png")
    out = work / "log.jsonl"
    replay_frames.main([str(work), "--out", str(out)])
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["frame"] for r in rows] == [0, 1, 2]
    assert rows[1]["motion"] > 0 and {"scene", "decision", "reason"} <= set(rows[0])
    with pytest.raises(SystemExit):
        replay_frames.main([str(work), "--out", str(ROOT / "replay.jsonl")])
