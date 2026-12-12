"""Shared area map-and-patrol model, and the scripted crossing policy that reads it.

An area model (game-packs/<profile>/areas/<stage>-<name>.json) holds one map per area in world coordinates that do
not move with the player: landmarks, the route through the area as an ordered list of landmark nodes, observation
points, and each guard's patrol route. The radar is only a window onto that map, centred on the player.

The policy decides one thing per call: from the node the player is confirmed at, may it cross to the next node now?

* A crossing is approved only when every expected guard is either seen now (fresh) and predicted clear of the
  crossing corridor for the whole crossing window, or bounded by a route that was logged live and never comes within
  vision range of the corridor.
* A guard that has left the radar window is stale. Its position is projected along its known route; a projection
  may choose where to observe from, but never by itself approves a crossing.
* A guard that was never seen, or is stale without a route, is unknown. Unknown means do not cross; moving to an
  observation point that is not itself a crossing is allowed.
* Nothing here reads a clock to advance. The caller confirms arrival at a node from the position it sees, and a
  timeout in the caller may only trigger recover or abort.

Every decision returns the log fields the plan requires (position, per-guard direction, last-seen time, predicted
clear window, decision and reason). Pure Python; no input is sent from here.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "aether.area_model.v1"
FRESH, STALE, UNKNOWN = "fresh", "stale", "unknown"


class AreaModelError(ValueError):
    pass


# ------------------------------------------------------------------------------------------------ geometry


Point = tuple[float, float]  # (x, z) world units


def _dist(a: Point, b: Point) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _seg_dist(p: Point, a: Point, b: Point) -> float:
    ax, az = a
    dx, dz = b[0] - ax, b[1] - az
    L2 = dx * dx + dz * dz
    if L2 == 0:
        return _dist(p, a)
    t = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - az) * dz) / L2))
    return _dist(p, (ax + t * dx, az + t * dz))


def _polyline_len(pts: Sequence[Point]) -> float:
    return sum(_dist(a, b) for a, b in zip(pts, pts[1:], strict=False))


def _point_at(pts: Sequence[Point], s: float) -> tuple[Point, float]:
    """Point at arc length s along pts (clamped) and the heading there (radians, atan2(dz, dx))."""
    if len(pts) == 1:
        return pts[0], 0.0
    for a, b in zip(pts, pts[1:], strict=False):
        d = _dist(a, b)
        if s <= d or b is pts[-1]:
            t = 0.0 if d == 0 else max(0.0, min(1.0, s / d))
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])), math.atan2(b[1] - a[1], b[0] - a[0])
        s -= d
    a, b = pts[-2], pts[-1]
    return b, math.atan2(b[1] - a[1], b[0] - a[0])


def _sees(guard: Point, heading: float, p: Point, rng: float, half_angle: float, near: float) -> bool:
    d = _dist(guard, p)
    if d <= near:
        return True
    if d > rng:
        return False
    ang = math.atan2(p[1] - guard[1], p[0] - guard[0]) - heading
    ang = (ang + math.pi) % (2 * math.pi) - math.pi
    return abs(ang) <= half_angle


# ------------------------------------------------------------------------------------------------ patrol routes


@dataclass(frozen=True)
class PatrolRoute:
    """A logged patrol: turn points in order, walked at `speed` units/s, as a loop or back and forth."""

    points: tuple[Point, ...]
    speed: float
    loop: bool = True
    pauses: tuple[float, ...] = ()  # seconds held at each point (0 when not logged)

    @property
    def length(self) -> float:
        pts = list(self.points) + ([self.points[0]] if self.loop else [])
        return _polyline_len(pts)

    def _path(self) -> list[Point]:
        pts = list(self.points)
        return pts + [pts[0]] if self.loop else pts + pts[-2::-1]

    def nearest_s(self, p: Point) -> float:
        path, best, best_s, s = self._path(), math.inf, 0.0, 0.0
        for a, b in zip(path, path[1:], strict=False):
            d = _seg_dist(p, a, b)
            seg = _dist(a, b)
            if d < best - 1e-9:
                t = (
                    0.0
                    if seg == 0
                    else max(0.0, min(1.0, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / seg**2))
                )
                best, best_s = d, s + t * seg
            s += seg
        return best_s

    def project(self, last: Point, heading: float, dt: float) -> tuple[Point, float]:
        """Where a guard last seen at `last` is expected `dt` seconds later (pauses ignored: a lower bound on travel)."""
        path = self._path()
        total = _polyline_len(path)
        if total == 0 or self.speed <= 0:
            return last, heading
        s0 = self.nearest_s(last)
        # on a back-and-forth path the same point is passed twice; pick the pass whose heading matches
        if not self.loop:
            alt = total - s0
            h0 = _point_at(path, s0)[1]
            h1 = _point_at(path, alt)[1]
            if abs(((heading - h1 + math.pi) % (2 * math.pi)) - math.pi) < abs(
                ((heading - h0 + math.pi) % (2 * math.pi)) - math.pi
            ):
                s0 = alt
        return _point_at(path, (s0 + self.speed * dt) % total)

    def min_distance_to(self, a: Point, b: Point) -> float:
        path = self._path()
        best = min(_seg_dist(p, a, b) for p in path)
        for p, q in zip(path, path[1:], strict=False):
            best = min(best, _seg_dist(a, p, q), _seg_dist(b, p, q))
        return best


def learn_route(
    samples: Iterable[tuple[float, float, float]], *, turn_deg: float = 35.0, min_step: float = 150.0
) -> PatrolRoute:
    """Build a PatrolRoute from logged guard samples (t, x, z): turn points where the heading changes by more than
    `turn_deg`, the walking speed from the moving samples, and loop vs back-and-forth from whether the path
    revisits its first turn point in the same direction. Raises AreaModelError on too few moving samples."""
    pts = [(float(t), float(x), float(z)) for t, x, z in samples]
    pts.sort()
    moved: list[tuple[float, float, float]] = []
    for p in pts:
        if not moved or _dist(p[1:], moved[-1][1:]) >= min_step:
            moved.append(p)
    if len(moved) < 3:
        raise AreaModelError("learn_route needs at least three samples that move")
    speeds = [_dist(b[1:], a[1:]) / (b[0] - a[0]) for a, b in zip(moved, moved[1:], strict=False) if b[0] - a[0] > 0]
    speeds.sort()
    speed = speeds[len(speeds) // 2]
    turns: list[Point] = [moved[0][1:]]
    pauses: list[float] = [0.0]
    prev_h = None
    for a, b in zip(moved, moved[1:], strict=False):
        h = math.atan2(b[2] - a[2], b[1] - a[1])
        if prev_h is not None:
            dh = abs(((h - prev_h + math.pi) % (2 * math.pi)) - math.pi)
            if math.degrees(dh) > turn_deg:
                turns.append(a[1:])
                pauses.append(max(0.0, (b[0] - a[0]) - _dist(b[1:], a[1:]) / speed))
        prev_h = h
    # a back-and-forth patrol reverses (turn near 180 degrees) at its ends; a loop never does
    reversals = 0
    hs = [math.atan2(b[2] - a[2], b[1] - a[1]) for a, b in zip(moved, moved[1:], strict=False)]
    for h0, h1 in zip(hs, hs[1:], strict=False):
        if math.degrees(abs(((h1 - h0 + math.pi) % (2 * math.pi)) - math.pi)) > 150:
            reversals += 1
    loop = reversals == 0
    uniq: list[Point] = []
    keep_p: list[float] = []
    for p, w in zip(turns, pauses, strict=False):
        if all(_dist(p, q) > min_step for q in uniq):
            uniq.append(p)
            keep_p.append(w)
    return PatrolRoute(tuple(uniq), speed, loop, tuple(keep_p))


# ------------------------------------------------------------------------------------------------ the model


@dataclass(frozen=True)
class Guard:
    id: str
    role: str
    present: str  # "from_start" or "after:<event id>"
    route: PatrolRoute | None
    route_status: str  # "to_log" | "logged" | "documented"


@dataclass(frozen=True)
class AreaModel:
    stage: str
    name: str
    landmarks: Mapping[str, Point]
    nodes: tuple[str, ...]
    low_nodes: frozenset[str]
    observation_points: tuple[str, ...]
    peek_points: tuple[tuple[str, str], ...]  # (landmark, node it is reached from without a crossing)
    final_requires_seen: tuple[str, ...]
    guards: tuple[Guard, ...]
    vision_range: float
    half_angle: float  # radians
    near: float
    speed: float
    radar_half_extent: float | None
    raw: Mapping[str, Any] = field(repr=False, default_factory=dict)

    def point(self, node: str) -> Point:
        return self.landmarks[node]

    def expected_guards(self, seen_events: Iterable[str]) -> list[Guard]:
        seen = set(seen_events)
        return [g for g in self.guards if g.present == "from_start" or g.present.removeprefix("after:") in seen]


def validate_model(doc: Mapping[str, Any]) -> list[str]:
    p: list[str] = []
    if doc.get("schema") != SCHEMA:
        p.append(f"schema is not {SCHEMA}")
    if not isinstance(doc.get("stage"), str):
        p.append("stage missing")
    lms = doc.get("landmarks")
    ids: set[str] = set()
    if not isinstance(lms, list) or not lms:
        p.append("landmarks missing")
    else:
        for i, lm in enumerate(lms):
            if not isinstance(lm, Mapping) or not isinstance(lm.get("id"), str):
                p.append(f"landmarks[{i}] has no id")
                continue
            if lm["id"] in ids:
                p.append(f"landmark {lm['id']} repeated")
            ids.add(lm["id"])
            for k in ("x", "z"):
                if isinstance(lm.get(k), bool) or not isinstance(lm.get(k), (int, float)):
                    p.append(f"landmark {lm['id']}: {k} is not a number")
            if not lm.get("source"):
                p.append(f"landmark {lm['id']}: no source")
    route = doc.get("route") or {}
    nodes = route.get("nodes") or []
    if len(nodes) < 2:
        p.append("route needs at least two nodes")
    for key in ("nodes", "low_nodes", "observation_points"):
        for n in route.get(key) or []:
            if n not in ids:
                p.append(f"route.{key}: unknown landmark {n!r}")
    for i, pk in enumerate(route.get("peek_points") or []):
        if not isinstance(pk, Mapping) or pk.get("at") not in ids or pk.get("from") not in nodes:
            p.append(f"route.peek_points[{i}]: needs at=<landmark> and from=<route node>")
        elif not pk.get("source"):
            p.append(f"route.peek_points[{i}]: no source")
    events = {e.get("id") for e in doc.get("events") or [] if isinstance(e, Mapping)}
    for e in route.get("final_requires_seen") or []:
        if e not in events:
            p.append(f"route.final_requires_seen: unknown event {e!r}")
    gids: set[str] = set()
    for g in doc.get("guards") or []:
        gid = g.get("id")
        if gid in gids:
            p.append(f"guard {gid} repeated")
        gids.add(gid)
        pres = g.get("present", "")
        if pres != "from_start" and not (pres.startswith("after:") and pres[6:] in events):
            p.append(f"guard {gid}: present must be from_start or after:<event id>")
        st = g.get("route_status")
        if st not in ("to_log", "logged", "documented"):
            p.append(f"guard {gid}: bad route_status {st!r}")
        if st != "to_log" and len(g.get("route") or []) < 2:
            p.append(f"guard {gid}: route_status {st} needs at least two route points")
        if not g.get("source"):
            p.append(f"guard {gid}: no source")
    for f in doc.get("facts") or []:
        if f.get("status") not in ("documented", "not_found", "recorded"):
            p.append(f"fact {f.get('fact', '?')[:40]!r}: bad status")
        if f.get("status") != "not_found" and not f.get("source"):
            p.append(f"fact {f.get('fact', '?')[:40]!r}: no source")
    v = doc.get("vision") or {}
    for k in ("range_units", "half_angle_deg", "near_units"):
        if not isinstance(v.get(k), (int, float)):
            p.append(f"vision.{k} missing")
    return p


def model_from_doc(doc: Mapping[str, Any]) -> AreaModel:
    problems = validate_model(doc)
    if problems:
        raise AreaModelError("; ".join(problems))
    route = doc["route"]
    guards = []
    for g in doc.get("guards") or []:
        pr = None
        if g["route_status"] != "to_log":
            pr = PatrolRoute(
                tuple((float(a), float(b)) for a, b in g["route"]),
                float(g.get("speed_units_s") or doc.get("speed_units_s") or 0),
                bool(g.get("loop", True)),
                tuple(g.get("pauses") or ()),
            )
        guards.append(Guard(g["id"], g.get("role", ""), g["present"], pr, g["route_status"]))
    v = doc["vision"]
    radar = doc.get("radar") or {}
    return AreaModel(
        stage=doc["stage"],
        name=doc.get("name", doc["stage"]),
        landmarks={lm["id"]: (float(lm["x"]), float(lm["z"])) for lm in doc["landmarks"]},
        nodes=tuple(route["nodes"]),
        low_nodes=frozenset(route.get("low_nodes") or ()),
        observation_points=tuple(route.get("observation_points") or ()),
        peek_points=tuple((pk["at"], pk["from"]) for pk in route.get("peek_points") or ()),
        final_requires_seen=tuple(route.get("final_requires_seen") or ()),
        guards=tuple(guards),
        vision_range=float(v["range_units"]),
        half_angle=math.radians(float(v["half_angle_deg"])),
        near=float(v["near_units"]),
        speed=float(doc.get("speed_units_s") or 2700),
        radar_half_extent=radar.get("half_extent_units"),
        raw=doc,
    )


def load_area(stage: str, profile: str = "mgs1", root: Path | None = None) -> AreaModel:
    folder = (root or ROOT) / "game-packs" / profile / "areas"
    for f in sorted(folder.glob(f"{stage}*.json")):
        doc = json.loads(f.read_text(encoding="utf-8"))
        if doc.get("stage") == stage:
            return model_from_doc(doc)
    raise AreaModelError(f"no area model for stage {stage!r} in {folder}")


# ------------------------------------------------------------------------------------------------ the policy


@dataclass(frozen=True)
class Sighting:
    """One guard as last observed. `seen_at` is the caller's clock when it was last seen; `visible` says whether it
    is on screen (radar window or game view) in the current frame. heading is radians, atan2(dz, dx)."""

    guard_id: str
    pos: Point
    heading: float
    seen_at: float
    visible: bool
    source: str = "radar"  # radar | view | memory (memory is logged as a check, never a decision source in stage 1)


@dataclass(frozen=True)
class Decision:
    action: str  # cross | observe | hold | handoff | done
    target: str | None  # node or observation point to move to
    reason: str
    log: Mapping[str, Any]


class AreaPolicy:
    """Scripted crossing policy over an AreaModel. One instance per attempt; feed it what is seen, ask decide()."""

    def __init__(
        self,
        model: AreaModel,
        *,
        margin: float = 1.5,
        corridor: float = 400.0,
        arrive_tol: float = 600.0,
        usable_facts: Iterable[str] | None = None,
        gate_facts: Iterable[str] = (),
        veto: Any = None,
    ):
        """usable_facts: facts whose recognizer met its accuracy bar (perception.usable_facts). When given, a
        crossing whose gate_facts are not all usable is handed to the owner (action "handoff") instead of being
        decided on a reading that is not trusted. veto: optional callable(log) -> bool from the learning loop; it
        can only refuse a crossing the rules approved, never approve one they refused."""
        self.model = model
        self.usable_facts = None if usable_facts is None else frozenset(usable_facts)
        self.gate_facts = tuple(gate_facts)
        self.veto = veto
        self.margin = margin  # clear window must be margin x the crossing time (open question 4 sets the number)
        self.corridor = corridor  # half width of the crossing corridor, units
        self.arrive_tol = arrive_tol
        self.at = 0  # index into model.nodes of the last confirmed node
        self.sightings: dict[str, Sighting] = {}
        self.events_seen: set[str] = set()

    # ---- inputs

    def see(self, s: Sighting) -> None:
        self.sightings[s.guard_id] = s

    def lost(self, guard_id: str) -> None:
        """The guard left the screen this frame: keep its last sighting, now stale."""
        s = self.sightings.get(guard_id)
        if s is not None and s.visible:
            self.sightings[guard_id] = Sighting(s.guard_id, s.pos, s.heading, s.seen_at, False, s.source)

    def event_seen(self, event_id: str) -> None:
        self.events_seen.add(event_id)

    def confirm_position(self, pos: Point) -> bool:
        """Advance the node cursor only when the seen position is at the next node. Returns True on advance."""
        nxt = self.at + 1
        if nxt < len(self.model.nodes) and _dist(pos, self.model.point(self.model.nodes[nxt])) <= self.arrive_tol:
            self.at = nxt
            return True
        return False

    # ---- the decision

    def guard_state(self, g: Guard) -> str:
        s = self.sightings.get(g.id)
        if s is None:
            return UNKNOWN
        if s.visible:
            return FRESH
        return STALE if g.route is not None else UNKNOWN

    def decide(self, pos: Point, now: float) -> Decision:
        m = self.model
        if self.at >= len(m.nodes) - 1:
            return Decision("done", None, "at the last node", {"position": pos, "node": m.nodes[self.at]})
        a_id, b_id = m.nodes[self.at], m.nodes[self.at + 1]
        if self.usable_facts is not None:
            missing = [f for f in self.gate_facts if f not in self.usable_facts]
            if missing:
                why = f"recognisers below their accuracy bar for {missing}: hand control to the owner"
                log = {"position": pos, "from": a_id, "to": b_id, "missing_facts": missing, "decision": "handoff"}
                return Decision("handoff", None, why, log)
        a, b = m.point(a_id), m.point(b_id)
        cross_s = _dist(a, b) / m.speed
        window = cross_s * self.margin
        guards_log: dict[str, Any] = {}
        blockers: list[str] = []
        unknowns: list[str] = []
        stale_proj: dict[str, Point] = {}
        for g in m.expected_guards(self.events_seen):
            st = self.guard_state(g)
            s = self.sightings.get(g.id)
            entry: dict[str, Any] = {
                "state": st,
                "direction": None if s is None else round(s.heading, 3),
                "last_seen": None if s is None else s.seen_at,
                "source": None if s is None else s.source,
                "route": g.route_status,
            }
            bounded = (
                g.route is not None
                and g.route_status == "logged"
                and g.route.min_distance_to(a, b) > m.vision_range + self.corridor
            )
            if bounded:
                entry["clear_for_s"] = math.inf
                entry["basis"] = "logged route never comes within vision range of the corridor"
            elif st == FRESH:
                clear = self._clear_for(g, s, a, b, window)
                entry["clear_for_s"] = clear
                entry["basis"] = "seen now" + (
                    ", projected on its route" if g.route else ", held still at its last pose"
                )
                if clear < window:
                    blockers.append(g.id)
            elif st == STALE:
                proj, h = g.route.project(s.pos, s.heading, now - s.seen_at)
                stale_proj[g.id] = proj
                entry["projected"] = (round(proj[0]), round(proj[1]))
                entry["clear_for_s"] = None
                entry["basis"] = "stale: projection informs where to observe only"
                unknowns.append(g.id)
            else:
                entry["clear_for_s"] = None
                entry["basis"] = "unknown: never seen, or off screen with no route"
                unknowns.append(g.id)
            guards_log[g.id] = entry
        missing_seen = (
            [e for e in m.final_requires_seen if e not in self.events_seen] if self.at + 1 == len(m.nodes) - 1 else []
        )
        log = {
            "position": pos,
            "from": a_id,
            "to": b_id,
            "crossing_s": round(cross_s, 2),
            "window_s": round(window, 2),
            "guards": guards_log,
        }
        if blockers:
            return Decision(
                "hold", None, f"cone covers the crossing within the window: {blockers}", {**log, "decision": "hold"}
            )
        if unknowns:
            obs = self._observation_point(pos, stale_proj)
            if obs is not None:
                why = f"unknown or stale {unknowns}: move to an observation point, do not cross"
                return Decision("observe", obs, why, {**log, "decision": "observe"})
            why = f"unknown or stale {unknowns} and no observation point without a crossing"
            return Decision("hold", None, why, {**log, "decision": "hold"})
        if missing_seen:
            return Decision(
                "hold", None, f"final step needs {missing_seen} seen on screen", {**log, "decision": "hold"}
            )
        if self.veto is not None and self.veto(log):
            return Decision(
                "hold", None, "the learned crossing model refused this crossing", {**log, "decision": "hold"}
            )
        why = "every expected guard is seen or route-bounded and clear for the window"
        return Decision("cross", b_id, why, {**log, "decision": "cross"})

    def _clear_for(self, g: Guard, s: Sighting, a: Point, b: Point, window: float, step: float = 0.1) -> float:
        """Seconds from now that the guard's cone stays off the corridor a-b (capped at the window)."""
        m = self.model
        samples = [(a[0] + (b[0] - a[0]) * i / 8, a[1] + (b[1] - a[1]) * i / 8) for i in range(9)]
        t = 0.0
        while t <= window + 1e-9:
            if g.route is not None:
                gp, gh = g.route.project(s.pos, s.heading, t)
            else:
                gp, gh = s.pos, s.heading
            reach = m.vision_range + self.corridor
            for p in samples:
                if _dist(gp, p) <= reach and _sees(gp, gh, p, reach, m.half_angle, m.near + self.corridor):
                    return t
            t += step
        return window

    def _observation_point(self, pos: Point, stale: Mapping[str, Point]) -> str | None:
        """An observation point reachable without a crossing: a peek point listed for the current node (covered
        by the model's own data), or the current node itself when the player has drifted off it. Among peek points,
        prefer one whose radar window would contain a stale guard's projected position."""
        m = self.model
        here = m.nodes[self.at]
        peeks = [pk for pk, frm in m.peek_points if frm == here]
        if peeks:
            half = m.radar_half_extent
            if half and stale:
                for pk in peeks:
                    c = m.point(pk)
                    if any(abs(q[0] - c[0]) <= half and abs(q[1] - c[1]) <= half for q in stale.values()):
                        return pk
            return peeks[0]
        if here in m.observation_points and _dist(pos, m.point(here)) > self.arrive_tol:
            return here
        return None


__all__ = [
    "AreaModel",
    "AreaModelError",
    "AreaPolicy",
    "Decision",
    "Guard",
    "PatrolRoute",
    "Sighting",
    "learn_route",
    "load_area",
    "model_from_doc",
    "validate_model",
]
