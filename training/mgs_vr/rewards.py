"""Points for what happened, from rewards.json. The numbers live in that file only."""

import json
from pathlib import Path

PATH = Path(__file__).with_name("rewards.json")
SCHEMA = "aether.vr-rewards.v1"


def load(mode="sneaking", path=PATH):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA:
        raise ValueError(f"unknown rewards schema {doc.get('schema')!r}")
    extra = doc["modes"].get(mode, {})
    unknown = set(extra) - set(doc["default"])
    if unknown:
        raise ValueError(f"rewards for {mode} name unknown events: {sorted(unknown)}")
    return {**doc["default"], **extra}


def score(events, points):
    missing = set(events) - set(points)
    if missing:
        raise KeyError(f"no points set for {sorted(missing)}")
    return sum(points[name] * count for name, count in events.items())
