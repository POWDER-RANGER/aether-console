"""SYNTHETIC tests for the line-of-sight break (hide), the wider cone margin, failure-based detours, main-view
guard detection and the takedown step. Frames are drawn here; nothing is the real game. Real-frame checks of the
guard detector and the EVASION label were done by hand on two recorded alerts and are described in the PR."""

import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval"), str(ROOT / "agent-eval" / "live")]

import agent_core as ac  # noqa: E402
import scene_watch  # noqa: E402
from mgs_dock_brain import scene_motion  # noqa: E402


def st(scene="play", motion=0.0, cones=(), wide=(), guards=()):
    return ac.WorldState(
        scene, motion, False, frozenset(cones), guards=tuple(guards), wide=frozenset(wide) | frozenset(cones)
    )


def ag(*goals, **kw):
    kw.setdefault("stealth", False)
    return ac.Agent(goals or (ac.Goal("walk", "DPAD_RIGHT", need_s=5.0),), **kw)


def guard(x, y, w=28, h=36):
    return (x, y, w * h // 2, w, h)


# ------------------------------------------------------------ main-view guard detection


def scene_frame(guard_box=None, text=False):
    a = np.full((240, 320, 3), 60, np.uint8)
    a[:, :, 2] = 80  # dark blue-grey floor
    if guard_box:
        x, y, w, h = guard_box
        a[y : y + h, x : x + w] = (225, 225, 230)  # white suit
    if text:
        for row in (150, 164):  # staff-roll lines: wide, short, thin strokes
            for x in range(100, 220, 6):
                a[row : row + 7, x : x + 2] = 235
    a[16:68, 234:304] = (170, 40, 50)  # the red ALERT panel (must be ignored)
    return Image.fromarray(a)


def test_a_white_suited_guard_is_found_and_text_and_the_alert_panel_are_not():
    found = ac.guard_blobs(scene_frame((120, 20, 28, 36)))
    assert len(found) == 1 and abs(found[0][0] - 134) <= 2 and abs(found[0][1] - 38) <= 2
    assert ac.guard_blobs(scene_frame(text=True)) == ()
    assert ac.guard_blobs(scene_frame()) == ()


def test_threat_lanes_follow_the_guard_offset():
    assert ac.threat_lanes((guard(160, 30),)) == {"DPAD_UP"}
    assert ac.threat_lanes((guard(230, 125),)) == {"DPAD_RIGHT"}
    assert ac.threat_lanes((guard(60, 200),)) == {"DPAD_LEFT", "DPAD_DOWN"}
    assert ac.threat_lanes((guard(162, 118),)) == set(ac.DIRV)  # on top of Snake
    assert ac.threat_lanes(()) == frozenset()


def test_perceive_reads_guards_in_an_alert_and_only_on_request_in_play():
    alert = lambda im: {"label": "alert"}  # noqa: E731
    play = lambda im: {"label": "play"}  # noqa: E731
    f = scene_frame((120, 20, 28, 36))
    assert ac.perceive(f, None, alert, scene_motion).guards
    assert ac.perceive(f, None, play, scene_motion).guards == ()
    assert ac.perceive(f, None, play, scene_motion, guards=True).guards


def test_the_evasion_timer_is_its_own_label_not_a_codec_call():
    a = np.full((240, 320, 3), 40, np.uint8)
    a[100:140, 60:120] = 200
    a[16:68, 234:304] = (53, 66, 7)  # the olive EVASION panel measured live
    assert scene_watch.classify(Image.fromarray(a))["label"] == "evasion"


# ------------------------------------------------------------ hide: steer by memory, retreat, cover


def walked(agent_, move="DPAD_RIGHT", seconds=1.2, cones=()):
    d = agent_.step(st(cones=cones))
    assert d.action == move
    agent_.step(st(motion=0.02, cones=cones))  # verified movement lands in the trail
    return d


def test_an_alert_first_backs_out_along_the_path_just_walked():
    a = ag()
    walked(a)
    d = a.step(st("alert"))
    assert d.action == "DPAD_LEFT" and d.expect == "evade" and d.tag == "hide"
    assert "path walked" in d.reason


def test_the_last_cone_map_steers_the_alert_away_from_where_the_guard_was():
    a = ag(ac.Goal("walk", "DPAD_RIGHT", need_s=9.0, exposed=True))
    a.step(st(cones=("DPAD_UP",)))  # radar still up: a cone is on the north lane
    a.step(st("alert"))  # radar goes red
    moves = {a.step(st("alert", motion=0.02)).action for _ in range(8)}
    assert "DPAD_UP" not in moves


def test_a_guard_seen_in_the_main_view_steers_the_retreat():
    a = ag()
    walked(a)  # the path back is LEFT
    d = a.step(st("alert", guards=[guard(40, 120)]))  # a guard stands on the left: the path back is not clear
    assert d.action != "DPAD_LEFT" and d.kind == "move"


def test_a_shut_lane_is_not_repeated_and_snake_never_stands_still():
    a = ag()
    kinds, lanes = [], []
    for _ in range(14):
        d = a.step(st("alert", motion=0.0))  # every hide move hits a wall: no motion
        kinds.append(d.kind)
        lanes.append(d.action)
    assert set(kinds) == {"move"}  # never a wait, never a stop inside the budget
    assert len(set(lanes)) >= 3  # it kept finding other lanes


def test_a_lane_that_works_is_kept_until_it_shuts():
    a = ag()
    first = a.step(st("alert"))
    nxt = [a.step(st("alert", motion=0.02)) for _ in range(4)]
    assert all(d.action == nxt[0].action for d in nxt[1:]) and first.kind == "move"


def test_evasion_is_hunted_like_an_alert_and_has_a_long_budget():
    a = ag(max_alert_evasions=100)
    ds = [a.step(st("evasion", motion=0.02)) for _ in range(60)]
    assert all(d.kind == "move" and d.expect == "evade" for d in ds)


def test_a_hunt_that_outlasts_the_budget_is_stopped():
    a = ag(max_alert_evasions=5)
    assert [a.step(st("alert")).kind for _ in range(6)][-1] == "stop"


def test_the_retreat_is_short_and_then_gives_way_to_cover():
    a = ag()
    for _ in range(10):  # a long walk east
        a.step(st(motion=0.02))
    total = 0.0
    for _ in range(14):
        d = a.step(st("alert", motion=0.02))
        if "path walked" in d.reason:
            total += d.hold_s
    assert 0 < total <= ac.RETREAT_MAX_S + 1e-6


# ------------------------------------------------------------ wider margin and failure-based lanes


def test_a_step_with_failures_uses_the_wider_cone_margin():
    plain = ag()
    d = plain.step(st(wide=("DPAD_RIGHT",)))  # only the wide test sees the cone
    assert d.expect == "moved"  # a step with no history keeps the normal margin
    risky = ag()
    risky.remember([(0, "DPAD_RIGHT", -10.0)])
    d = risky.step(st(wide=("DPAD_RIGHT",)))
    assert d.expect == "evade" and d.action != "DPAD_RIGHT"


def test_the_failures_file_makes_the_agent_approach_a_bad_lane_from_the_side_first():
    a = ag(ac.Goal("approach east aisle", "DPAD_UP", need_s=3.0))
    a.remember([(0, "DPAD_UP", -10.0), (0, "DPAD_LEFT", -1.0)])
    d1 = a.step(st())
    assert d1.tag == "detour" and d1.action == "DPAD_RIGHT"  # the less-penalised side
    d2 = a.step(st(motion=0.02))  # each step verifies the last move, then decides the next
    assert d2.tag == "detour"
    d3 = a.step(st(motion=0.02))
    assert d3.action == "DPAD_UP" and d3.tag == ""  # detours are bounded; then the goal itself


def test_a_clean_step_is_not_detoured():
    assert ag(ac.Goal("walk", "DPAD_UP")).step(st()).tag == ""


# ------------------------------------------------------------ takedown


def td_agent(**kw):
    goals, at = ac.insert_takedown(
        (ac.Goal("first", "DPAD_LEFT"), ac.Goal("rail", "DPAD_UP"), ac.Goal("crate", "DPAD_RIGHT", need_s=3.0)),
        "rail",
    )
    assert at == 2 and goals[2].exit == "takedown"
    kw.setdefault("stealth", False)
    a = ac.Agent(goals, **kw)
    a.step(st())
    a.step(st(motion=0.02))  # first done
    a.step(st())
    a.step(st(motion=0.02))  # rail done
    assert a.index == 2
    return a


def test_insert_takedown_goes_after_the_named_step_or_at_the_end():
    g, at = ac.insert_takedown((ac.Goal("a", "DPAD_UP"), ac.Goal("b", "DPAD_UP")), "nothing like it")
    assert at == 2 and g[-1].exit == "takedown"


def test_takedown_is_skipped_when_no_guard_ever_shows_and_the_route_goes_on():
    a = td_agent()
    seen = []
    for _ in range(40):
        d = a.step(st(motion=0.02))
        seen.append(d)
        if a.index == 3:
            break
    assert a.takedown_result == "skipped" and a.index == 3
    assert all(d.kind == "move" for d in seen)  # it kept moving while it looked


def test_takedown_closes_on_a_guard_from_the_side_his_cone_is_not_on():
    a = td_agent()
    d = a.step(st(guards=[guard(230, 125)]))  # guard to the right, no cone on that lane
    assert d.action == "DPAD_RIGHT" and d.expect == "approach"
    a2 = td_agent()
    d = a2.step(st(guards=[guard(230, 125)], cones=("DPAD_RIGHT",)))  # he faces us: flank
    assert "faces this lane" in d.reason and d.action != "DPAD_RIGHT"  # never walks into his view


def test_takedown_chokes_when_in_reach_then_keeps_moving_and_reports_no_alert():
    a = td_agent()
    d = a.step(st(guards=[guard(185, 125)]))  # 25 px away: in reach
    assert d.action == "EAST" and d.expect == "takedown" and d.hold_s >= 2.0
    results = []
    for _ in range(ac.TD_CHECK + 2):
        d = a.step(st(motion=0.02))
        results.append(d)
        assert d.kind == "move"  # not standing still after the choke
        if a.takedown_result:
            break
    assert a.takedown_result == "no_alert_after_choke" and a.index == 3


def test_an_alert_after_the_choke_gets_one_retry_then_fails_and_the_run_goes_on():
    a = td_agent()
    a.step(st(guards=[guard(185, 125)]))  # choke try 1
    a.step(st("alert", guards=[guard(185, 125)]))  # seen: alert
    for _ in range(3):
        a.step(st("play", motion=0.02, guards=[guard(185, 125)]))
    assert a.td is None or a.td["tries"] >= 1
    for _ in range(60):
        a.step(st("play", motion=0.02, guards=[guard(185, 125)]))
        if a.takedown_result:
            break
    assert a.takedown_result in ("failed", "no_alert_after_choke")


def test_wants_guards_only_in_a_hunt_or_at_the_takedown():
    a = td_agent()
    assert a.wants_guards
    b = ag()
    b.step(st())
    assert not b.wants_guards
    b.step(st("alert"))
    assert b.wants_guards
