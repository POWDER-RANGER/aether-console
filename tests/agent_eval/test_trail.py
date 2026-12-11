"""SYNTHETIC tests for the waypoint navigator: a simulated world with simple kinematics, no game, no input.
They show the logic follows a trail, slides around a wall, backs out of an alert and an oxygen drop, and never
returns a standing-still move. They say nothing about the live game."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import telemetry as tl  # noqa: E402
import trail as tr  # noqa: E402

SPEED = 3000.0


def _pts(*xz, crawl=()):
    return [{"x": x, "z": z, "crawl": i in crawl} for i, (x, z) in enumerate(xz)]


class World:
    def __init__(self, start, wall=None, alert_at=None, o2_fn=None):
        self.pos, self.wall, self.alert_at, self.o2_fn = list(start), wall, alert_at, o2_fn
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
        for nx, nz in (
            (self.pos[0] + dx, self.pos[1] + dz),
            (self.pos[0] + dx, self.pos[1]),
            (self.pos[0], self.pos[1] + dz),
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
