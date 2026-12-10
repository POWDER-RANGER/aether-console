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
    kw.setdefault("stealth", False)  # these tests are about evading and scoring; stealth has its own file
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


def test_a_watched_goal_lane_is_not_entered_even_when_the_route_does_not_flag_it():
    a = agent(ac.Goal("cross", "DPAD_RIGHT"))  # live 2026-12-10: unflagged steps walked straight into a cone
    d = a.step(state(cones={"DPAD_RIGHT"}))
    assert d.expect == "evade" and d.action != "DPAD_RIGHT"


def test_the_alert_panel_is_not_read_as_cones():
    stub = lambda im: {"label": "alert"}  # noqa: E731
    red = np.full((240, 320, 3), 90, np.uint8)
    red[16:68, 234:304] = (170, 40, 50)
    assert ac.perceive(Image.fromarray(red), None, stub, scene_motion).cones == frozenset()


def test_the_move_that_walked_into_sight_is_penalised_even_if_the_alert_shows_during_an_evasion():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", need_s=5.0))
    a.step(state())  # goal move RIGHT
    a.step(state(motion=0.02, cones={"DPAD_RIGHT"}))  # sees a cone ahead: evades
    a.step(state("alert"))  # the alert arrives while the evasion is pending
    assert a.bad_moves[0]["DPAD_RIGHT"] == ac.SCORES["alert"]
    assert any(e["outcome"] == "alert_after" for e in a.log)


def test_alert_breaks_line_of_sight_away_from_the_cone():
    a = agent(ac.Goal("cross", "DPAD_RIGHT"))
    d = a.step(state("alert"))  # no cone data in an alert: back out the way we came
    assert d.action == "DPAD_LEFT" and d.expect == "evade"


def test_evasion_budget_stops_the_agent_instead_of_looping():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True), max_evasions=3)
    kinds = [a.step(state(motion=0.02, cones={"DPAD_RIGHT"})).kind for _ in range(5)]
    assert kinds[:3] == ["move"] * 3 and kinds[3] == "stop"
    assert "evasion budget" in a.stopped


def test_every_lane_watched_is_a_retreat_not_a_wait_and_the_budget_ends_it():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True), max_evasions=2)
    d = a.step(state(cones=set(ac.DIRV)))
    assert d.kind == "move" and d.action == "DPAD_LEFT" and "retreating" in d.reason
    a.step(state(motion=0.02, cones=set(ac.DIRV)))
    assert a.step(state(motion=0.02, cones=set(ac.DIRV))).kind == "stop"


def test_radar_haze_is_not_a_cone_but_pink_alert_cones_are():
    haze = np.full((240, 320, 3), 90, np.uint8)
    haze[16:68, 234:304] = (36, 85, 107)  # the blue wash seen over the radar in the recordings
    assert ac.cone_directions(Image.fromarray(haze)) == frozenset()
    pink = frame()
    a = np.asarray(pink).copy()
    cx, cy = 234 + 35, 16 + 26
    a[cy - 4 : cy + 5, cx - 20 : cx - 9] = (108, 67, 80)
    assert ac.cone_directions(Image.fromarray(a)) == {"DPAD_LEFT"}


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


def test_a_codec_call_is_never_walked_through_even_at_the_lift():
    a = agent(ac.Goal("left", "DPAD_LEFT"))
    assert a.step(state("codec")).kind == "move"  # a lone codec-looking frame is not believed (EVASION reads green)
    b = agent(ac.Goal("left", "DPAD_LEFT"))
    assert [b.step(state("codec")).kind for _ in range(ac.CODEC_CONFIRM)][-1] == "skip"
    c = agent(ac.Goal("left", "DPAD_LEFT"))
    c.step(state())
    c.step(state(motion=0.02))
    assert c.phase == "lift"
    assert [c.step(state("codec")).kind for _ in range(ac.CODEC_CONFIRM)][-1] == "skip"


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
    assert by["cross entry passage"].exit == "moved" and by["cross entry passage"].need_s == 1.38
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
    a = ac.Agent(ac.goals_from_route(ROUTE), skip_action="START", stealth=False)
    out = ac.replay(frames, a, stub, scene_motion)
    kinds = {d.kind for _, d in out}
    assert kinds <= {"move", "tap", "skip"}
    assert out[3][1].expect == "evade" and out[3][1].action != "DPAD_UP"  # away from the cone seen before the alert
    assert a.log and all("sent" in e for e in a.log if e["outcome"] != "alert_after")


# ---------------------------------------------------------------- recorded-run fixes (2026-12-10 replay)


def test_a_goal_needs_its_route_seconds_not_one_frame_of_movement():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", need_s=1.0), ac.Goal("up", "DPAD_UP"), hold_s=0.4)
    d = a.step(state())
    assert d.hold_s == 0.4
    d = a.step(state(motion=0.02))
    assert a.index == 0 and d.action == "DPAD_RIGHT" and a.log[-1]["outcome"] == "moved"
    a.step(state(motion=0.02))
    assert a.index == 0  # 0.8 s so far
    d = a.step(state(motion=0.02))
    assert a.index == 1 and d.action == "DPAD_UP"


def test_the_last_hold_of_a_goal_is_trimmed_to_what_is_left():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", need_s=0.6), hold_s=0.4)
    a.step(state())
    d = a.step(state(motion=0.02))
    assert d.hold_s == pytest.approx(0.2)


def test_a_repeated_capture_is_not_a_wall_and_not_a_step():
    a = agent(ac.Goal("up", "DPAD_UP", need_s=1.0))
    first = a.step(state())
    stale = ac.WorldState("play", 0.0, False, frozenset(), stale=True)
    for _ in range(ac.STALE_LIMIT):
        assert a.step(stale) is first  # same move keeps going; nothing verified
    assert a.blocked == 0 and not a.log
    d = a.step(stale)  # a long run of identical frames is judged on what it shows
    assert a.blocked == 1 and d.kind == "move"


def test_identical_frames_are_stale_and_new_frames_are_not():
    stub = lambda im: {"label": "play"}  # noqa: E731
    assert ac.perceive(frame(), frame(), stub, scene_motion).stale
    assert not ac.perceive(frame(shift=12), frame(), stub, scene_motion).stale
    assert not ac.perceive(frame(), None, stub, scene_motion).stale


def moving(dt, **kw):
    return ac.WorldState("play", 0.02, False, frozenset(), dt=dt, **kw)


def test_crawl_gives_up_loudly_when_the_camera_never_cuts():
    a = agent(ac.Goal("crawl through pipe", "DPAD_UP", exit="cut", max_s=1.0), hold_s=0.4)
    a.step(state())
    for _ in range(6):
        d = a.step(moving(0.25))
    assert d.kind == "stop" and "no camera cut" in d.reason


def test_progress_counts_the_time_the_action_really_ran():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", need_s=1.0), hold_s=0.4)
    a.step(state())
    a.step(moving(0.1))  # the hold was cut short by a safety check
    assert a.progress == pytest.approx(0.1) and a.index == 0


def test_after_the_route_the_agent_paces_at_the_lift_and_never_idles():
    a = agent(ac.Goal("left", "DPAD_LEFT"))
    a.step(state())
    d = a.step(state(motion=0.02))
    assert a.phase == "lift" and d.kind == "move" and d.expect == "pace"
    moves = [d.action]
    for _ in range(5):
        moves.append(a.step(state(motion=0.02)).action)
    assert set(moves) == {"DPAD_UP", "DPAD_DOWN"} and moves[0] != moves[1]
    assert a.step(state("no_radar")).kind == "move"  # the ride is not a reason to stand still


def test_lift_pacing_avoids_watched_lanes_and_alerts_evade():
    a = agent(ac.Goal("left", "DPAD_LEFT"))
    a.step(state())
    a.step(state(motion=0.02))
    d = a.step(state(motion=0.02, cones={"DPAD_UP", "DPAD_DOWN"}))
    assert d.action in ("DPAD_LEFT", "DPAD_RIGHT")
    d = a.step(state("alert", cones={"DPAD_UP"}))
    assert d.expect == "evade" and d.action != "DPAD_UP"


def test_lift_budget_ends_the_run_instead_of_pacing_forever():
    a = agent(ac.Goal("left", "DPAD_LEFT"))
    a.step(state())
    d = a.step(state(motion=0.02))
    for _ in range(int(ac.LIFT_BUDGET_S / 0.3) + 5):
        d = a.step(state(motion=0.02))
        if d.kind == "stop":
            break
    assert d.kind == "stop" and "lift budget" in d.reason


def test_respawn_restarts_the_route_and_clears_progress():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", need_s=2.0))
    a.step(state())
    a.step(state(motion=0.02))
    assert a.progress > 0
    a.step(state("continue"))
    a.step(state("dock_spawn"))
    assert a.index == 0 and a.progress == 0.0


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


def test_an_alert_keeps_evading_past_the_normal_budget_and_varies_the_lane():
    a = agent(ac.Goal("cross", "DPAD_RIGHT", exposed=True), max_evasions=2)
    moves = [a.step(state("alert")) for _ in range(12)]
    assert all(d.kind == "move" and d.expect == "evade" for d in moves)  # never stands, never gives up at 2
    assert len({d.action for d in moves}) >= 3  # backs out, then tries each side


def test_an_alert_that_never_ends_is_finally_stopped():
    a = agent(ac.Goal("cross", "DPAD_RIGHT"), max_alert_evasions=5)
    last = [a.step(state("alert")) for _ in range(6)][-1]
    assert last.kind == "stop"
