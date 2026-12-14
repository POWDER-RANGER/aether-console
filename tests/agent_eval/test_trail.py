"""SYNTHETIC tests for the waypoint navigator: a simulated world with simple kinematics, no game, no input.
They show the logic follows a trail, slides around a wall, backs out of an alert and an oxygen drop, and never
returns a standing-still move. They say nothing about the live game."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import telemetry as tl  # noqa: E402
import trail as tr  # noqa: E402

SPEED = 3000.0


def _pts(*xz, crawl=()):
    return [{"x": x, "z": z, "crawl": i in crawl} for i, (x, z) in enumerate(xz)]


class World:
    def __init__(self, start, wall=None, alert_at=None, o2_fn=None, slide="xz"):
        self.pos, self.wall, self.alert_at, self.o2_fn = list(start), wall, alert_at, o2_fn
        self.slide = slide  # which single-axis part a blocked step tries first
        self.stage, self.t = "s00a", 0.0
        self.sent = []

    def gs(self, alert=0, stance=None):
        o2 = self.o2_fn(self.pos) if self.o2_fn else 1024
        raw = {"o2": o2} if stance is None else {"o2": o2, "stance": stance}
        return tl.GameState(self.t, stage=self.stage, x=int(self.pos[0]), z=int(self.pos[1]), alert=alert, raw=raw)

    def apply(self, mv):
        self.sent.append(mv)
        if mv.kind != "move":
            return
        # One combined step, as the game moves both axes at once. Into a wall, slide along it: try the x part,
        # then the z part. Fixed order, so the result never depends on set iteration order (hash seed).
        k = SPEED * mv.hold_s * (0.7 if len(mv.buttons) == 2 else 1)
        dx = sum(tr.AXIS[b][0] for b in sorted(mv.buttons)) * k
        dz = sum(tr.AXIS[b][1] for b in sorted(mv.buttons)) * k
        x_only, z_only = (self.pos[0] + dx, self.pos[1]), (self.pos[0], self.pos[1] + dz)
        for nx, nz in (
            (self.pos[0] + dx, self.pos[1] + dz),
            *((x_only, z_only) if self.slide == "xz" else (z_only, x_only)),
        ):
            if not (self.wall and self.wall[0] <= nx <= self.wall[1] and self.wall[2] <= nz <= self.wall[3]):
                self.pos = [nx, nz]
                break
        self.t += mv.hold_s


def _run(world, nav, steps=400, alert_fn=None):
    for _ in range(steps):
        mv = nav.step(world.gs(alert_fn(world) if alert_fn else 0))
        if mv.kind in ("done", "stop"):
            return mv
        world.apply(mv)
        assert mv.kind == "tap" or mv.buttons, "a step must never be a standing-still move"
    return None


def test_follows_trail_to_the_end_and_noticing_the_stage_change():
    pts = _pts((0, 0), (2000, 0), (2000, -3000), (-1000, -3000))
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=60)
    assert tr._dist(w.pos, (-1000, -3000)) < 700
    w.stage = "s01a"
    assert nav.step(w.gs()).kind == "done"


def test_slides_around_a_wall():
    pts = _pts((0, 0), (4000, 0), (8000, 0))
    nav, w = tr.Nav(pts), World((0, 0), wall=(1800, 2400, -600, 600))
    _run(w, nav, steps=200)
    assert w.pos[0] > 7000, w.pos  # got past the wall


@pytest.mark.parametrize("slide", ["xz", "zx"])
@pytest.mark.parametrize(
    "wall",
    [(1800, 2400, -600, 600), (1800, 2400, -2000, 600), (1800, 2400, -600, 2000), (1800, 4000, -300, 300)],
)
def test_wall_slide_order_does_not_loop(slide, wall):
    """Open risk from 2026-12-11: with the other slide order the navigator looped between sliding clear and cutting
    back into the same wall. Not reproduced by the current navigator (2026-12-13); this keeps it that way."""
    nav, w = tr.Nav(_pts((0, 0), (4000, 0), (8000, 0))), World((0, 0), wall=wall, slide=slide)
    end = _run(w, nav, steps=300)
    assert end is not None and "final waypoint" in end.why, end
    assert w.pos[0] > 7000 and sum(m.kind == "move" for m in w.sent) < 150


def test_alert_backs_out_along_walked_path_then_resumes():
    pts = _pts((0, 0), (3000, 0), (6000, 0), (9000, 0))
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=8)
    here = w.pos[0]
    for _ in range(6):  # alert: must move back toward x=0
        mv = nav.step(w.gs(alert=3))
        assert "back out" in mv.why or "back to the trail" in mv.why
        w.apply(mv)
    assert w.pos[0] < here
    for _ in range(50):  # clear again: carries on to the end
        mv = nav.step(w.gs(alert=0))
        w.apply(mv)
    assert w.pos[0] > 8000


def test_oxygen_drop_outside_crawl_backs_out_but_crawl_is_allowed():
    pts = _pts((0, 0), (3000, 0), (6000, 0))
    nav, w = tr.Nav(pts), World((0, 0), o2_fn=lambda p: 1024 if p[0] < 2500 else 500)
    mv = None
    for _ in range(30):
        mv = nav.step(w.gs())
        w.apply(mv)
    assert w.pos[0] < 4000  # kept being pulled back instead of pressing on into the water
    crawl_pts = _pts((0, 0), (3000, 0), (6000, 0), crawl=(1, 2))
    nav2, w2 = tr.Nav(crawl_pts), World((0, 0), o2_fn=lambda p: 650 if p[0] > 1500 else 1024)
    _run(w2, nav2, steps=60)
    assert w2.pos[0] > 5000  # planned crawl segment: low oxygen there is expected, not a panic


def test_crouches_for_low_section_and_stands_after():
    pts = _pts((0, 0), (1500, 0), (3000, 0), (4500, 0), (6000, 0), (7500, 0), crawl=(2, 3))
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=120)
    taps = [m for m in w.sent if m.kind == "tap"]
    assert len(taps) == 2 and all("SOUTH" in t.buttons for t in taps)


def test_gives_up_when_truly_blocked():
    pts = _pts((0, 0), (9000, 0))
    nav, w = tr.Nav(pts), World((0, 0), wall=(1000, 99999, -99999, 99999))
    end = _run(w, nav, steps=400)
    assert end is not None and end.kind == "stop" and "blocked" in end.why


def test_no_reading_stops():
    assert tr.Nav(_pts((0, 0))).step(None).kind == "stop"


def test_real_trail_file_is_wellformed():
    d = json.loads((ROOT / "game-packs" / "mgs1" / "dock-trail.json").read_text(encoding="utf-8"))
    assert d["stage"] == "s00a" and len(d["points"]) > 50 and d["points"][-1].get("final")


# --- fixes from the 2026-12-11 independent review (all SYNTHETIC) -------------------------------------------------
def test_stuck_budget_refills_with_progress():
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav = tr.Nav(pts)
    nav.stuck_total = 500  # lifetime count must not end the run; only consecutive stuck steps do
    w = World((0, 0))
    assert _run(w, nav, steps=150) is None or w.pos[0] > 10000


def test_oxygen_exemption_covers_the_window_after_the_crawl_ends():
    pts = _pts((0, 0), (1000, 0), (2000, 0), (3000, 0), (4000, 0), (5000, 0), (6000, 0), crawl=(1, 2))
    nav = tr.Nav(pts)
    nav.i = 3  # target just past the last crawl waypoint
    assert nav.in_crawl() is True
    nav.i = 6
    assert nav.in_crawl() is False


def test_repeated_alert_at_the_same_spot_gives_up_instead_of_looping():
    pts = _pts((0, 0), (3000, 0), (6000, 0), (9000, 0))
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=8)
    end = None
    for _k in range(40):
        for alert in (3, 0):  # alert, then clear, over and over at the same place
            for _ in range(3):
                mv = nav.step(w.gs(alert=alert))
                if mv.kind == "stop":
                    end = mv
                    break
                w.apply(mv)
            if end:
                break
        if end:
            break
    assert end is not None and "giving up" in end.why


def test_teleport_relocalises_forward_not_back_to_the_start():
    # a trail that doubles back on itself: point 6 sits right next to point 1
    pts = _pts((0, 0), (2000, 0), (4000, 0), (6000, 0), (6000, -2000), (3000, -2000), (2100, 100), (0, 3000))
    nav = tr.Nav(pts)
    nav.best, nav.i, nav.last_pos = 6, 6, (2100.0, 100.0)
    gs = tl.GameState(0.0, stage="s00a", x=2050, z=50, raw={})
    nav.last_pos = (-9000.0, -9000.0)  # a jump of more than TELEPORT units
    nav.step(gs)
    assert nav.i >= 5, nav.i


def test_first_reading_after_reset_localises_instead_of_walking_to_waypoint_zero():
    pts = _pts((0, 0), (2000, 0), (4000, 0), (6000, 0), (8000, 0))
    nav = tr.Nav(pts)
    nav.reset()
    mv = nav.step(tl.GameState(0.0, stage="s00a", x=6100, z=0, raw={}))
    assert nav.i >= 3 and mv.kind in ("move", "tap")


def test_final_waypoint_reports_instead_of_nudging_forever():
    pts = _pts((0, 0), (1000, 0))
    nav, w = tr.Nav(pts), World((900, 0))
    end = _run(w, nav, steps=400)
    assert end is not None and end.kind == "stop" and "final waypoint" in end.why


def test_undo_tap_does_not_commit_the_crouch_state():
    pts = _pts((0, 0), (500, 0), (1000, 0), (1500, 0), (2000, 0), crawl=(2, 3))
    nav, w = tr.Nav(pts), World((900, 0))
    mv = nav.step(w.gs())
    assert mv.kind == "tap" and nav.crouched
    nav.undo_tap()
    assert not nav.crouched


def test_stance_reading_beats_the_assumption_when_already_crouched():
    """SYNTHETIC: a restart mid-run leaves the player crouched. Seeing stance 1, the navigator must not tap (a tap
    would stand the player up under the low section) and must not think it is standing."""
    pts = _pts((0, 0), (500, 0), (1000, 0), (1500, 0), (2000, 0), crawl=(2, 3))
    nav, w = tr.Nav(pts), World((900, 0))
    mv = nav.step(w.gs(stance=1))
    assert mv.kind == "move" and nav.crouched


def test_stance_reading_triggers_a_crouch_when_something_stood_the_player_up():
    """SYNTHETIC: assumed crouched, game says standing (after the cool-down): the navigator taps crouch again."""
    pts = _pts((0, 0), (500, 0), (1000, 0), (1500, 0), (2000, 0), crawl=(2, 3))
    nav, w = tr.Nav(pts), World((900, 0))
    assert nav.step(w.gs(stance=0)).kind == "tap"  # first crouch tap
    kinds = []
    for _ in range(
        tr.TAP_COOL + 2
    ):  # the player is held in place; still reads standing: trusted for the cool-down, then corrected
        mv = nav.step(w.gs(stance=0))
        kinds.append(mv.kind)
    assert kinds[: tr.TAP_COOL] == ["move"] * tr.TAP_COOL  # no second tap while the first takes effect
    assert "tap" in kinds[tr.TAP_COOL :]


# --- height, oxygen budget, safe exit and varied retries (all SYNTHETIC: a simulated world, never the game) ----------
def _hpts(*xyz, crawl=(), o2=None):
    pts = [{"x": x, "z": 0, "y": y, "crawl": i in crawl} for i, (x, y) in enumerate(xyz)]
    for i, p in enumerate(pts):
        if o2 is not None:
            p["o2"] = o2[i]
    return pts


def _gs(x, y, z=0, o2=1024, alert=0, life=256):
    return tl.GameState(0.0, stage="s00a", x=int(x), y=int(y), z=int(z), life=life, alert=alert, raw={"o2": o2})


class PipeWorld:
    """SYNTHETIC 1-D world along x. The height comes from y_fn(x); oxygen falls while below tr.SURFACE_Y, refills above."""

    def __init__(self, x=0.0, y_fn=lambda x: 1000, o2=1024, drain=15, fill=40):
        self.x, self.y_fn, self.o2, self.drain, self.fill = x, y_fn, o2, drain, fill
        self.y_override = None

    @property
    def y(self):
        return self.y_override if self.y_override is not None else self.y_fn(self.x)

    def gs(self, alert=0):
        return _gs(self.x, self.y, o2=int(self.o2), alert=alert)

    def apply(self, mv):
        if mv.kind == "move":
            dx = sum(tr.AXIS[b][0] for b in mv.buttons) * SPEED * mv.hold_s
            self.x += dx
        if self.y < tr.SURFACE_Y:
            self.o2 = max(0, self.o2 - self.drain)
        else:
            self.o2 = min(1024, self.o2 + self.fill)


def test_localisation_uses_height_when_the_trail_doubles_over_itself():
    """SYNTHETIC: two waypoints share x,z but one is 2000 lower; the first reading picks the one at the player's height."""
    pts = _hpts((0, 1000), (3000, 1000), (6000, 1000), (3000, -1000), (0, -1000))
    pts[3]["z"], pts[1]["z"] = 100, 100
    low = tr.Nav(pts)
    low.step(_gs(3000, -950, 100))
    high = tr.Nav(pts)
    high.step(_gs(3000, 1020, 100))
    assert low.i >= 3 and high.i <= 2, (low.i, high.i)


def test_a_waypoint_straight_above_or_below_does_not_count_as_reached():
    """SYNTHETIC: the player passes every waypoint in x,z but 2000 units lower: the target must not advance."""
    nav = tr.Nav(_hpts((0, 1000), (600, 1000), (1200, 1000), (1800, 1000), (2400, 1000), (3000, 1000)))
    nav.step(_gs(0, 1000))
    for x in (600, 1200, 1800):
        nav.step(_gs(x, -1000))
    assert nav.i <= 1, nav.i


def test_wrong_layer_retraces_to_the_last_matching_point_then_resumes():
    """SYNTHETIC: deeper than the trail after waypoint 4: it backs out toward the points where the height matched,
    then carries on once the height matches again; the event is logged as a layer event."""
    pts = _hpts(*[(i * 600, 1000) for i in range(14)])
    nav, w = tr.Nav(pts), PipeWorld()
    for _ in range(14):
        w.apply(nav.step(w.gs()))
    here = w.x
    assert here > 2400
    w.y_override = -400  # now 1400 too deep, far from every waypoint's height
    moves = []
    for _ in range(12):
        mv = nav.step(w.gs())
        moves.append(mv)
        assert mv.kind == "move" and mv.buttons, "never standing still"
        w.apply(mv)
    assert nav.mode == "layer" and any("wrong layer" in m.why for m in moves)
    assert w.x < here, "retraced back toward the matching points"
    assert nav.summary()["wrong_layer"] == 1
    w.y_override = None  # the height matches again
    for _ in range(40):
        w.apply(nav.step(w.gs()))
    assert nav.mode == "route" and w.x > 6000


def test_wrong_layer_over_and_over_gives_up():
    """SYNTHETIC: the same wrong layer at the same waypoint more than LAYER_LIMIT times stops with a reason."""
    pts = _hpts(*[(i * 600, 1000) for i in range(10)])
    nav, w = tr.Nav(pts), PipeWorld()
    for _ in range(8):
        w.apply(nav.step(w.gs()))
    end = None
    for _ in range(12):
        w.y_override = -800
        for _ in range(40):
            mv = nav.step(w.gs())
            if mv.kind == "stop":
                end = mv
                break
            w.apply(mv)
        if end:
            break
        w.y_override = None
        for _ in range(6):
            w.apply(nav.step(w.gs()))
    assert end is not None and "wrong layer" in end.why


def test_missing_heights_leave_every_height_rule_off():
    """SYNTHETIC: a trail without y and readings without y behave as before (no layer events, no height gate)."""
    nav = tr.Nav(_pts((0, 0), (3000, 0), (6000, 0)))
    w = World((0, 0))
    _run(w, nav, steps=40)
    assert nav.summary()["wrong_layer"] == 0 and w.pos[0] > 5000


def test_build_o2_profile_takes_the_row_nearest_in_time():
    """SYNTHETIC rows: the oxygen at each waypoint is the row nearest its t; no t or no rows gives None."""
    pts = [{"x": 0, "z": 0, "t": 1.0}, {"x": 1, "z": 0, "t": 2.4}, {"x": 2, "z": 0}]
    rows = [{"t": 0.9, "s": ["s00a", 0, 0, 0, 256, 0, 1000]}, {"t": 2.5, "s": ["s00a", 0, 0, 0, 256, 0, 900]}]
    assert tr.build_o2_profile(pts, rows) == [1000, 900, None]
    assert tr.build_o2_profile(pts, []) == [None, None, None]


def _pipe(deep, n=20, step=0.0):
    ys = [-1500 if deep[0] <= k <= deep[1] else 1000 for k in range(n)]
    human = [1024 - int(step * max(0, k - deep[0] + 1)) if deep[0] <= k <= deep[1] else 1024 for k in range(n)]
    return ys, human, _hpts(*[(k * 600, ys[k]) for k in range(n)], o2=human)


def test_oxygen_budget_retraces_out_of_a_long_pipe_and_never_drowns():
    """SYNTHETIC: a long pipe (waypoints 2-15) and oxygen draining faster than the human profile allows. The bot walks
    back to the nearer surface (behind it), refills there, and oxygen never reaches 0."""
    ys, human, pts = _pipe((2, 15), step=3)
    nav = tr.Nav(pts)
    w = PipeWorld(y_fn=lambda x: ys[max(0, min(19, round(x / 600)))], drain=40)
    lowest, back_x = 1024, None
    end = None
    for _ in range(300):
        mv = nav.step(w.gs())
        if mv.kind == "stop":  # after O2_LIMIT exits at the same place it gives up, and says so
            end = mv
            break
        assert mv.kind == "tap" or mv.buttons, "never standing still"
        w.apply(mv)
        lowest = min(lowest, w.o2)
        if nav.o2_leave and w.y >= tr.SURFACE_Y and back_x is None:
            back_x = w.x
    assert nav.summary()["oxygen_exits"] >= 1
    assert lowest > 400 and back_x is not None and back_x <= 800, (lowest, back_x)
    assert end is not None and "oxygen budget" in end.why


def test_oxygen_budget_goes_forward_when_the_far_surface_is_nearer():
    """SYNTHETIC: a short pipe (waypoints 2-9); late in it the surface ahead is nearer by trail length than the one
    behind, so the exit walks on, and the bot finishes the trail."""
    ys, human, pts = _pipe((2, 9), step=40)
    nav = tr.Nav(pts)
    w = PipeWorld(y_fn=lambda x: ys[max(0, min(19, round(x / 600)))], drain=60)
    lowest = 1024
    for _ in range(80):
        mv = nav.step(w.gs())
        assert mv.kind == "tap" or mv.buttons
        w.apply(mv)
        lowest = min(lowest, w.o2)
    assert nav.summary()["oxygen_exits"] >= 1
    assert lowest > 0 and w.x > 9000, (lowest, w.x)


def test_oxygen_floor_applies_even_inside_a_planned_crawl_with_no_profile():
    """SYNTHETIC: no human profile; below O2_FLOOR in a crawl window still walks out instead of pressing on."""
    pts = _hpts(*[(i * 600, -1500 if 1 <= i <= 6 else 1000) for i in range(10)], crawl=range(1, 7))
    nav = tr.Nav(pts)
    nav.step(_gs(1800, -1500, o2=1024))
    mv = nav.step(_gs(1800, -1500, o2=tr.O2_FLOOR - 10))
    assert nav.o2_leave and "oxygen budget" in mv.why


def test_exit_step_walks_to_the_surface_and_never_stands_still():
    """SYNTHETIC: from deep in the pipe the exit walks the trail to the nearest waypoint at or above SURFACE_Y, then
    keeps moving in small steps there."""
    ys = [1000, 1000, -1500, -1500, -1500, -1500, -1500, 1000, 1000]
    pts = _hpts(*[(i * 600, ys[i]) for i in range(9)])
    nav = tr.Nav(pts)
    w = PipeWorld(x=2 * 600, y_fn=lambda x: ys[max(0, min(8, round(x / 600)))])
    first = nav.exit_step(w.gs())
    assert first.kind == "move" and "DPAD_LEFT" in first.buttons  # waypoint 1 (surface) is nearer than 7
    for _ in range(30):
        mv = nav.exit_step(w.gs())
        assert mv.kind == "move" and mv.buttons
        w.apply(mv)
    assert w.y >= tr.SURFACE_Y


def test_exit_step_without_heights_retraces_the_crumbs():
    """SYNTHETIC: no heights on the trail: the exit retraces where the player came from."""
    pts = _pts((0, 0), (3000, 0), (6000, 0), (9000, 0))
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=10)
    here = w.pos[0]
    for _ in range(6):
        mv = nav.exit_step(w.gs())
        assert mv.kind == "move" and mv.buttons
        w.apply(mv)
    assert w.pos[0] < here


def _alert_at(nav, w, steps=8):
    _run(w, nav, steps=steps)
    mv = None
    for _ in range(3):
        mv = nav.step(w.gs(alert=3))
        w.apply(mv)
    return mv


def test_alert_is_logged_and_survives_a_respawn_and_the_next_approach_differs():
    """SYNTHETIC: after an alert at a section the event is kept across reset(); the next approach to that section
    uses a different (slower) step length, while still never standing still."""
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav, w = tr.Nav(pts), World((0, 0))
    _alert_at(nav, w)
    assert nav.summary()["alerts"] == 1
    nav.reset()  # the runner does this after a respawn
    assert nav.summary()["alerts"] == 1 and nav.lives == 2
    w2 = World((0, 0))
    holds = []
    for _ in range(40):
        mv = nav.step(w2.gs())
        assert mv.kind == "tap" or mv.buttons
        w2.apply(mv)
        if mv.kind == "move" and "[slow]" in mv.why:
            holds.append(mv.hold_s)
    assert holds and max(holds) < tr.HOLD_S


def test_the_sidestep_retreat_belongs_to_the_approach_labelled_sidestep():
    """SYNTHETIC: each life walks to the same section and is alerted there. The approach labels cycle none, slow,
    sidestep, fast, slow+sidestep, fast+sidestep; the retreat starts sideways exactly after an approach whose
    variant has a sidestep (the label and the behaviour agree), and plainly otherwise."""
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav = tr.Nav(pts)
    seen = []
    for _ in range(6):
        w = World((0, 0))
        _run(w, nav, steps=8)
        var = nav.variant(nav.i)
        mv = nav.step(w.gs(alert=3))
        seen.append((var[0] if var else None, mv))
        nav.reset()  # respawn: the log survives
    assert [name for name, _ in seen] == [None, "slow", "sidestep", "fast", "slow+sidestep", "fast+sidestep"]
    for name, mv in seen:
        if name in ("sidestep", "slow+sidestep", "fast+sidestep"):
            assert "sidestep while backing out" in mv.why, (name, mv)
            assert mv.buttons <= {"DPAD_UP", "DPAD_DOWN"} and len(mv.buttons) == 1, (name, mv)
        else:
            assert "sidestep" not in mv.why and mv.buttons == {"DPAD_LEFT"}, (name, mv)


def test_summary_reports_how_far_a_life_got_before_its_first_alert():
    """SYNTHETIC: guard_free_reach is the furthest waypoint reached before any alert: waypoint 15 for the scripted
    12-step walk, and a later alert-free life that gets further raises it."""
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav, w = tr.Nav(pts), World((0, 0))
    _run(w, nav, steps=12)
    assert nav.i == 15
    nav.step(w.gs(alert=3))
    s = nav.summary()
    assert s["guard_free_reach"] == 15
    assert s["alerts"] == 1 and s["lives"] == 1
    nav.reset()
    w2 = World((0, 0))
    _run(w2, nav, steps=40)  # no alert this life: it ends well past waypoint 15
    s2 = nav.summary()
    assert s2["lives"] == 2 and s2["guard_free_reach"] > 15 and s2["alerts"] == 1


def test_an_oxygen_exit_that_cannot_reach_the_surface_stops_instead_of_walking_forever():
    """SYNTHETIC: every waypoint is below the surface and the player is held still at oxygen 300. The in-step exit
    gives up after O2_EXIT_STEPS steps with a reason instead of returning exit moves forever."""
    pts = _hpts(*[(k * 600, -1500) for k in range(10)], o2=[1024] * 10)
    nav = tr.Nav(pts)
    w = PipeWorld(y_fn=lambda x: -1500, drain=0)
    w.o2 = 300
    end = None
    for _ in range(tr.O2_EXIT_STEPS + 20):
        mv = nav.step(w.gs())  # the player never moves
        if mv.kind == "stop":
            end = mv
            break
        assert mv.kind == "tap" or mv.buttons
    assert end is not None and "oxygen exit took more than" in end.why


# --- fixes from the second independent review (2026-12-11, all SYNTHETIC) -----------------------------------------
def _exit_world(n=30):
    """SYNTHETIC: a trail with a long flooded pipe (waypoints 6-20, 15 long) and the human oxygen 1024 throughout, so
    any oxygen drop below the floor starts an exit."""
    ys = [-1500 if 6 <= k <= 20 else 1000 for k in range(n)]
    return ys, _hpts(*[(k * 600, ys[k]) for k in range(n)], o2=[1024] * n)


def test_an_oxygen_exit_does_not_log_a_bogus_wrong_layer_event():
    """SYNTHETIC: the player is deep in a long pipe, oxygen drops under the floor, the exit walks to the surface and
    ends. The walk is away from the target but is not a wrong layer: wrong_layer stays 0 and mode never becomes layer."""
    ys, pts = _exit_world()
    nav = tr.Nav(pts)
    w = PipeWorld(x=12 * 600.0, y_fn=lambda x: ys[max(0, min(29, round(x / 600)))], drain=40, fill=60)
    w.o2 = 400
    modes = set()
    for _ in range(80):
        mv = nav.step(w.gs())
        modes.add(nav.mode)
        if mv.kind == "stop":
            break
        w.apply(mv)
    s = nav.summary()
    assert s["oxygen_exits"] >= 1, s
    assert s["wrong_layer"] == 0 and "layer" not in modes, (s, modes)
    assert nav.wrong == 0 or not nav.o2_leave


def test_oxygen_and_layer_events_do_not_slow_the_approach_but_alerts_still_do():
    """SYNTHETIC: only alerts choose the guard-timing variant; a section with an oxygen event is approached at normal
    speed or faster, never [slow]."""
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav = tr.Nav(pts)
    nav.events.append(dict(kind="oxygen", life=1, i=5, x=0, z=0, y=0))
    nav.events.append(dict(kind="layer", life=1, i=6, x=0, z=0, y=0))
    assert nav.variant(5) is None and nav.hold_factor(5) == 1.0
    nav.events.append(dict(kind="alert", life=1, i=5, x=0, z=0, y=0))
    assert nav.variant(5)[0] == "slow" and nav.hold_factor(5) == 1.0  # slow is capped where the water is involved
    clean = tr.Nav(pts)
    clean.events.append(dict(kind="alert", life=1, i=5, x=0, z=0, y=0))
    assert clean.hold_factor(5) == 0.5


def test_an_unused_sidestep_does_not_fire_on_a_later_unrelated_retreat():
    """SYNTHETIC: an alert that clears after one step must not leave a sidestep armed for a later oxygen retreat."""
    pts = _pts(*[(i * 600, 0) for i in range(30)])
    nav, w = tr.Nav(pts), World((0, 0))
    for _ in range(3):  # alerts at the same section: the third retreat is from a [sidestep] approach
        w = World((0, 0))
        _run(w, nav, steps=8)
        nav.step(w.gs(alert=3))
        nav.step(w.gs(alert=0))  # clears at once: back to route
        assert nav.mode == "route" and nav.sidestep is None
        nav.reset()
    w = World((0, 0), o2_fn=lambda p: 1024)
    _run(w, nav, steps=8)
    w.o2_fn = lambda p: 650  # oxygen low outside any crawl: a plain retreat
    mv = nav.step(w.gs())
    assert "oxygen low" in mv.why and "sidestep" not in mv.why


def test_summary_sections_follow_the_same_rule_as_the_behaviour():
    """SYNTHETIC: events 6 apart are one section (as _near_events sees them), events 7 apart are two."""
    nav = tr.Nav(_pts(*[(i * 600, 0) for i in range(30)]))
    for i in (0, 6, 13):
        nav.events.append(dict(kind="alert", life=1, i=i, x=0, z=0, y=0))
    secs = nav.summary()["sections"]
    assert [(s["i"], s["alert"]) for s in secs] == [(0, 2), (13, 1)]


def test_a_malformed_human_run_row_does_not_crash_the_profile_and_bad_values_are_ignored():
    """SYNTHETIC: non-dict rows and string oxygen values are skipped; Nav drops non-number profile values."""
    pts = [{"x": 0, "z": 0, "t": 1.0}, {"x": 1, "z": 0, "t": 2.0}]
    prof = tr.build_o2_profile(pts, [[1, 2], "x", {"t": 1.0, "s": ["s00a", 0, 0, 0, 1, 0, "900"]}, {"t": 2.0, "s": []}])
    assert prof == [None, None]
    prof = tr.build_o2_profile(pts, [{"t": 1.0, "s": ["s00a", 0, 0, 0, 1, 0, 900]}])
    assert prof == [900, 900]
    nav = tr.Nav(pts, o2_profile=["900", 800])
    assert nav.o2s == [None, 800]


def test_stance_coupled_height_does_not_stall_the_real_trail_at_a_crawl_boundary():
    """SYNTHETIC regression: the player's height drops about 800 while crouched (crawl waypoints sit ~800 below standing
    ones). The walker stands on the waypoint the navigator is aiming at, in the stance the navigator last tapped, so
    the crouch before a crawl run is taken next to a STANDING waypoint and the stand-up comes only after the last crawl
    waypoint. The run must still pass every crawl entry and exit, stand up, and end on the final waypoint."""
    d = json.loads((ROOT / "game-packs" / "mgs1" / "dock-trail.json").read_text(encoding="utf-8"))
    pts = d["points"]
    assert any(p.get("crawl") for p in pts)
    nav = tr.Nav(pts, d["stage"])
    crouched = False
    end = None
    for _ in range(len(pts) * 6 + tr.FINAL_LIMIT):
        k = min(nav.i, len(pts) - 1)
        p = pts[k]
        y = p["y"] + (-tr.STANCE_DY if crouched and not p.get("crawl") else 0)
        y += tr.STANCE_DY if (not crouched and p.get("crawl")) else 0
        gs = tl.GameState(
            0.0,
            stage="s00a",
            x=int(p["x"]),
            y=int(y),
            z=int(p["z"]),
            life=256,
            alert=0,
            raw={"o2": 1024, "stance": 1 if crouched else 0},
        )
        mv = nav.step(gs)
        if mv.kind == "tap":
            crouched = not crouched
        if mv.kind in ("stop", "done"):
            end = mv
            break
    s = nav.summary()
    assert end is not None and "reached the final waypoint" in end.why, (end, nav.i)
    assert s["wrong_layer"] == 0 and nav.best >= len(pts) - 1, s
    assert not crouched, "ended crouched"
