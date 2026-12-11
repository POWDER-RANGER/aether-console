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

    def gs(self, alert=0):
        o2 = self.o2_fn(self.pos) if self.o2_fn else 1024
        return tl.GameState(
            self.t, stage=self.stage, x=int(self.pos[0]), z=int(self.pos[1]), alert=alert, raw={"o2": o2}
        )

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
