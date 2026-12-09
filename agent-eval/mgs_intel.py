"""Validate the observed PC bindings and inert, data-only MGS1 intel."""

import hashlib
import json
import math
from pathlib import Path

from mgs_dock_brain import Step
from mgs_landmark import CrateTurn

PATH = Path(__file__).resolve().parent.parent / "game-packs" / "mgs1" / "cargo-dock.intel.json"
BINDS = {
    "DPAD_UP": ("Up", 38),
    "DPAD_DOWN": ("Down", 40),
    "DPAD_LEFT": ("Left", 37),
    "DPAD_RIGHT": ("Backslash", 220),
    "SOUTH": ("Shift", 16),
    "KNOCK": ("Space", 32),
}
DIRS = tuple(BINDS)[:4]


def load_intel(path=PATH):
    raw = Path(path).read_bytes()
    if len(raw) > 64000:
        raise ValueError("Oversize intel")
    data = json.loads(raw)
    expected = (1, "mgs1-gog-2000", "cargo-dock", "normal", "observed-msi-pc-controller-options")
    if tuple(data.get(k) for k in ("schema", "game", "stage", "difficulty", "binding_profile")) != expected:
        raise ValueError("Wrong edition, stage, or binding profile")
    if data["controls"] != {k: v[0] for k, v in BINDS.items()}:
        raise ValueError("Unverified command bindings")
    ids = {}
    route = []
    for w in data["waypoints"]:
        ident = w["id"]
        action = w["action"]
        seconds = w["max_motion_s"]
        if (
            ident in ids
            or action not in (*DIRS, "SOUTH")
            or isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds)
            or not 0.08 <= seconds <= 5
        ):
            raise ValueError(f"Invalid waypoint: {ident!r}")
        if type(w["exposed"]) is not bool or not w["landmark"] or not w["evidence"]:
            raise ValueError("Missing route evidence")
        ids[ident] = len(route)
        route.append(Step(w["label"], action, seconds, w["exposed"]))
    if not route or len(route) > 30:
        raise ValueError("Unexpected route length")
    c = data["cover"]
    if (
        c["wall_direction"] not in DIRS
        or c["nonlethal"]["live_enabled"] is not False
        or data["stage_exit"]["enabled"] is not False
    ):
        raise ValueError("Unverified action or stage detector enabled")
    if not all(
        type(c[k]) is int and 2 <= c[k] <= 6 for k in ("min_blocked_samples", "wall_contact_samples", "clear_samples")
    ):
        raise ValueError("Unsafe cover sample count")
    if not 0.2 <= c["max_retreat_seconds"] <= 0.65 or not 0.5 <= c["observe_seconds"] <= 4:
        raise ValueError("Cover timings out of range")
    opts = dict(
        knock_index=ids[c["knock_checkpoint"]],
        wall_dir=c["wall_direction"],
        waits=c["min_blocked_samples"],
        contact=c["wall_contact_samples"],
        clear=c["clear_samples"],
        observe_s=c["observe_seconds"],
        retreat_s=c["max_retreat_seconds"],
        retreat_edges={ids[k] for k in c["retreat_edges"]},
        crossing_edges={ids[k] for k in c["crossing_checkpoints"]},
    )
    keys = {("EAST" if k == "KNOCK" else k): v[1] for k, v in BINDS.items()}
    return tuple(route), keys, opts, hashlib.sha256(raw).hexdigest()


def load_crate_turn(path=PATH):
    route, _, _, sha = load_intel(path)
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != sha:
        raise ValueError("Intel changed during validation")
    j = json.loads(raw)
    rule = j["landmark_routes"]["crate_south_turn"]
    if (rule["detector"], rule["from"], rule["next"], rule["confirm_frames"]) != (
        "crate_rail_v1",
        "crate_cover",
        "crate_face",
        2,
    ):
        raise ValueError("Unsupported crate turn cue")
    ids = [s["id"] for s in j["waypoints"]]
    a, b = map(ids.index, (rule["from"], rule["next"]))
    if b != a + 1 or route[a].action != "DPAD_RIGHT" or route[b].action != "DPAD_DOWN":
        raise ValueError("Unexpected detour direction")
    return CrateTurn(a, b, 2)
