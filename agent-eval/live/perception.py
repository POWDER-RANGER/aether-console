"""What the plan's gates need to know, which recognizer reads it, and how well it does on labelled frames.

Each FACT is one thing a gate depends on (the radar is on, a cone covers the lane east, the Game Over screen is
up, ...). Each has a recognizer (or None when nothing reads it yet), the kind of label it is scored against and
an accuracy bar. `score()` runs the recognizers over a labelled set and reports per-fact results; `usable_facts()`
returns the facts that met their bar on enough frames from enough different sources. A gate may use only usable
facts; when one it needs is not usable, the policy hands control to the owner instead of guessing.

Labelled sets are JSONL rows: {"source": id, "t": seconds, "frame": path under the frame cache, "prev": optional
path of the frame before, "labels": {fact: value}, "labelled_by": "telemetry" | "reading"}. Frames stay in the
local cache, outside the repository; only labels and scores are committed.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
for p in (HERE, HERE.parent):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

LANES = ("DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT")


@dataclass(frozen=True)
class Fact:
    id: str
    what: str
    kind: str  # bool | label | lanes | count
    recognizer: str | None  # name in RECOGNIZERS, None when nothing reads it yet
    bar: float  # minimum score (accuracy; for lanes, the lower of lane recall and lane precision)
    safety: bool  # a miss can cause an alert: needs more frames and the higher bar
    label_from: str  # where ground truth comes from


FACTS: tuple[Fact, ...] = (
    Fact("radar_on", "the radar is drawn (play with radar)", "bool", "radar_on", 0.98, True, "reading; telemetry"),
    Fact("alert", "an alert is under way (red radar panel)", "bool", "alert", 0.98, True, "reading; telemetry"),
    Fact("evasion", "the evasion timer replaces the radar", "bool", "evasion", 0.98, True, "reading; telemetry"),
    Fact("game_over", "the Game Over screen with Continue", "bool", "game_over", 0.99, True, "reading"),
    Fact("codec", "a Codec call is on screen", "bool", "codec", 0.95, False, "reading"),
    Fact("dock_spawn", "the verified Dock spawn view", "bool", "dock_spawn", 0.98, True, "reading"),
    Fact("cone_lanes", "lanes next to the player character a vision cone covers", "lanes", "cone_lanes", 0.97, True, "reading"),
    Fact("guards_in_view", "number of guards visible in the game view", "count", "guards_in_view", 0.9, True, "reading"),
    Fact("camera_change", "the game camera angle changed since the last frame", "bool", "camera_change", 0.95, False, "reading"),
    Fact("player_facing", "which way the player character faces", "label", None, 0.95, True, "reading; telemetry"),
    Fact("stance", "standing, crouched or crawling", "label", None, 0.95, True, "telemetry; reading"),
    Fact("player_position", "position on the area map", "label", None, 0.95, True, "telemetry only"),
    Fact("guard_facing", "which way each visible guard faces", "label", None, 0.9, True, "reading; telemetry"),
    Fact("pipe_exit", "the player character is fully out of the large pipe", "bool", None, 0.98, True, "reading"),
    Fact("lift_open", "the lift is down, open, and its guard has walked off", "bool", None, 0.98, True, "reading"),
)  # fmt: skip
FACT_BY_ID = {f.id: f for f in FACTS}

# Allowed values for the facts labelled with words, so every labeller writes the same thing (2026-12-13). Facing is
# the screen direction in the game picture, eight ways; guard_facing lists one per visible guard, left to right.
FACING = ("up", "down", "left", "right", "up-left", "up-right", "down-left", "down-right")
VALUES: Mapping[str, tuple[str, ...]] = {
    "player_facing": FACING,
    "guard_facing": FACING,
    "stance": ("standing", "crouched", "crawling"),
}

# Which facts each gate in RND_PLAN.md reads. A gate is usable only when all of its facts are.
GATES: Mapping[str, tuple[str, ...]] = {
    "start_state": ("dock_spawn", "radar_on", "player_facing", "stance"),
    "crossing": ("radar_on", "cone_lanes", "guards_in_view", "guard_facing", "alert", "player_position"),
    "camera_reacquire": ("camera_change", "player_facing", "player_position"),
    "pipe_exit": ("pipe_exit",),
    "lift_board": ("lift_open",),
    "failure_stop": ("game_over", "alert", "evasion"),
    "codec_skip": ("codec",),
}

MIN_FRAMES = {True: 200, False: 100}  # labelled frames per fact before a score counts (safety, other)
MIN_SOURCES = 3  # different players' videos (or own runs) behind those frames


# ----------------------------------------------------------------------------------------------- recognizers


def _scene(im):
    from scene_watch import classify

    return classify(im)


def _rec_radar_on(im, prev=None):
    return _scene(im)["label"] in ("play", "dock_spawn", "alert")


def _rec_alert(im, prev=None):
    return _scene(im)["label"] == "alert"


def _rec_evasion(im, prev=None):
    return _scene(im)["label"] == "evasion"


def _rec_game_over(im, prev=None):
    return _scene(im)["label"] == "continue"


def _rec_codec(im, prev=None):
    return _scene(im)["label"] == "codec"


def _rec_dock_spawn(im, prev=None):
    from mgs_scene_retry import dock_spawn

    return bool(dock_spawn(im))


def _rec_cone_lanes(im, prev=None):
    from agent_core import cone_directions

    return frozenset(cone_directions(im))


def _rec_guards(im, prev=None):
    from agent_core import guard_blobs

    return len(guard_blobs(im))


CAMERA_CHANGE_MOTION = 0.35  # share of changed pixels that marks a cut; fitted by fit_threshold() when labels exist


def _rec_camera_change(im, prev=None):
    if prev is None:
        return None
    from mgs_dock_brain import scene_motion

    return scene_motion(prev, im) >= CAMERA_CHANGE_MOTION


RECOGNIZERS: dict[str, Callable[..., Any]] = {
    "radar_on": _rec_radar_on,
    "alert": _rec_alert,
    "evasion": _rec_evasion,
    "game_over": _rec_game_over,
    "codec": _rec_codec,
    "dock_spawn": _rec_dock_spawn,
    "cone_lanes": _rec_cone_lanes,
    "guards_in_view": _rec_guards,
    "camera_change": _rec_camera_change,
}


# ----------------------------------------------------------------------------------------------- labelled sets


@dataclass(frozen=True)
class Row:
    source: str
    t: float
    frame: str
    labels: Mapping[str, Any]
    prev: str | None = None
    labelled_by: str = "reading"


def load_rows(paths: Iterable[Path]) -> list[Row]:
    rows: list[Row] = []
    for p in paths:
        for i, line in enumerate(Path(p).read_text(encoding="utf-8").splitlines()):
            if not line.strip():
                continue
            d = json.loads(line)
            bad = set(d.get("labels", {})) - set(FACT_BY_ID)
            if bad:
                raise ValueError(f"{p}:{i + 1}: unknown facts {sorted(bad)}")
            rows.append(
                Row(d["source"], float(d["t"]), d["frame"], d["labels"], d.get("prev"), d.get("labelled_by", "reading"))
            )
    return rows


def _normalise(fact: Fact, v: Any) -> Any:
    if v is None:
        return None
    if fact.kind == "lanes":
        lanes = frozenset(v)
        bad = lanes - set(LANES)
        if bad:
            raise ValueError(f"{fact.id}: unknown lanes {sorted(bad)}")
        return lanes
    if fact.kind == "bool":
        return bool(v)
    if fact.kind == "count":
        n = int(v)
        if n < 0 or n != v:
            raise ValueError(f"{fact.id}: count must be a whole number of at least 0, not {v!r}")
        return n
    if fact.id == "player_position":
        if not isinstance(v, (list, tuple)) or len(v) != 2 or not all(isinstance(x, (int, float)) for x in v):
            raise ValueError(f"{fact.id}: must be [x, y] on the area map, not {v!r}")
        return (float(v[0]), float(v[1]))
    allowed = VALUES.get(fact.id)
    if allowed is not None:
        items = v if fact.id == "guard_facing" else [v]
        if fact.id == "guard_facing" and not isinstance(v, (list, tuple)):
            raise ValueError(f"{fact.id}: must be a list, one facing per visible guard, not {v!r}")
        bad = [x for x in items if x not in allowed]
        if bad:
            raise ValueError(f"{fact.id}: {bad} not in {list(allowed)}")
        return tuple(v) if fact.id == "guard_facing" else v
    return v


# ----------------------------------------------------------------------------------------------- scoring


@dataclass
class FactScore:
    fact: str
    recognizer: str | None
    n: int = 0
    sources: set[str] = field(default_factory=set)
    correct: int = 0
    lane_tp: int = 0
    lane_fp: int = 0
    lane_fn: int = 0
    errors: list[tuple[str, float, Any, Any]] = field(default_factory=list)  # (source, t, expected, got), first 20

    @property
    def score(self) -> float | None:
        if self.n == 0:
            return None
        if FACT_BY_ID[self.fact].kind == "lanes":
            rec = self.lane_tp / (self.lane_tp + self.lane_fn) if self.lane_tp + self.lane_fn else 1.0
            prec = self.lane_tp / (self.lane_tp + self.lane_fp) if self.lane_tp + self.lane_fp else 1.0
            return min(rec, prec, self.correct / self.n)
        return self.correct / self.n

    @property
    def usable(self) -> bool:
        f = FACT_BY_ID[self.fact]
        return (
            f.recognizer is not None
            and self.n >= MIN_FRAMES[f.safety]
            and len(self.sources) >= MIN_SOURCES
            and self.score is not None
            and self.score >= f.bar
        )

    def status(self) -> str:
        f = FACT_BY_ID[self.fact]
        if f.recognizer is None:
            return "NOT IMPLEMENTED"
        if self.n == 0:
            return "not measured"
        if self.n < MIN_FRAMES[f.safety] or len(self.sources) < MIN_SOURCES:
            return f"too few frames ({self.n} from {len(self.sources)} sources)"
        return "usable" if self.usable else f"below bar {f.bar}"


def score(
    rows: Iterable[Row], load_frame: Callable[[str], Any], recognizers: Mapping[str, Callable] | None = None
) -> dict[str, FactScore]:
    recs = dict(RECOGNIZERS if recognizers is None else recognizers)
    out = {f.id: FactScore(f.id, f.recognizer) for f in FACTS}
    cache: dict[str, Any] = {}

    def img(path):
        if path not in cache:
            cache.clear() if len(cache) > 64 else None
            cache[path] = load_frame(path)
        return cache[path]

    for row in rows:
        for fid, want in row.labels.items():
            f = FACT_BY_ID[fid]
            fn = recs.get(f.recognizer) if f.recognizer else None
            if fn is None:
                continue
            want = _normalise(f, want)
            if want is None:
                continue
            got = _normalise(f, fn(img(row.frame), img(row.prev) if row.prev else None))
            if got is None:
                continue
            s = out[fid]
            s.n += 1
            s.sources.add(row.source)
            if got == want:
                s.correct += 1
            elif len(s.errors) < 20:
                s.errors.append((row.source, row.t, want, got))
            if f.kind == "lanes":
                s.lane_tp += len(want & got)
                s.lane_fp += len(got - want)
                s.lane_fn += len(want - got)
    return out


def usable_facts(scores: Mapping[str, FactScore]) -> frozenset[str]:
    return frozenset(fid for fid, s in scores.items() if s.usable)


def usable_gates(usable: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """Gate -> facts it still lacks (an empty tuple means the gate may run)."""
    have = set(usable)
    return {g: tuple(f for f in facts if f not in have) for g, facts in GATES.items()}


def report(scores: Mapping[str, FactScore]) -> list[dict[str, Any]]:
    rows = []
    for f in FACTS:
        s = scores[f.id]
        rows.append(
            {
                "fact": f.id,
                "recognizer": f.recognizer,
                "frames": s.n,
                "sources": len(s.sources),
                "score": None if s.score is None else round(s.score, 4),
                "bar": f.bar,
                "status": s.status(),
            }
        )
    return rows


# ----------------------------------------------------------------------------------------------- retraining


def fit_threshold(
    values: Iterable[float], labels: Iterable[bool], weights: Iterable[float] | None = None
) -> tuple[float, float]:
    """Pick the threshold t (predict True when value >= t) that maximises weighted accuracy. Returns (t, accuracy).
    Used to refit the scalar recognizers (radar colour counts, motion share) on labelled frames."""
    v = [float(x) for x in values]
    y = [bool(x) for x in labels]
    w = [1.0] * len(v) if weights is None else [float(x) for x in weights]
    if not v or len(v) != len(y) or len(v) != len(w):
        raise ValueError("fit_threshold needs equal, non-empty values, labels and weights")
    total = sum(w)
    cands = sorted(set(v))
    cands = [cands[0] - 1.0] + [(a + b) / 2 for a, b in zip(cands, cands[1:], strict=False)] + [cands[-1] + 1.0]
    best_t, best = cands[0], -1.0
    for t in cands:
        acc = sum(wi for vi, yi, wi in zip(v, y, w, strict=True) if (vi >= t) == yi) / total
        if acc > best + 1e-12:
            best_t, best = t, acc
    return best_t, best


__all__ = [
    "FACTS",
    "FACT_BY_ID",
    "GATES",
    "LANES",
    "MIN_FRAMES",
    "MIN_SOURCES",
    "RECOGNIZERS",
    "Fact",
    "FactScore",
    "Row",
    "fit_threshold",
    "load_rows",
    "report",
    "score",
    "usable_facts",
    "usable_gates",
]
