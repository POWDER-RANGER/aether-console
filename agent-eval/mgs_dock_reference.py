"""Load the Dock reference (command cards, room profile, conflicts, capture queue). Reference only.

Every claim carries an evidence label and a source key; nothing here can authorize an input.
"""

import json
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "game-packs" / "mgs1" / "dock-reference.json"
LABELS = {"VERIFIED_MSI", "DOCUMENTED", "HEARD", "INFERRED", "CONFLICT", "UNVERIFIED"}
FORBIDDEN = {"actions", "inputs", "frames", "route"}


def _walk(node, where="root"):
    if isinstance(node, dict):
        bad = FORBIDDEN & node.keys()
        if bad:
            raise ValueError(f"{where}: executable field {sorted(bad)} in reference data")
        for k, v in node.items():
            _walk(v, f"{where}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            _walk(v, f"{where}[{i}]")


def _labelled(item, where, sources):
    if item.get("label") not in LABELS:
        raise ValueError(f"{where}: missing or unknown evidence label")
    if "source" in item and item["source"] not in sources and not item["source"].startswith("owner"):
        raise ValueError(f"{where}: unknown source {item['source']!r}")


def load_reference(path=PATH):
    raw = Path(path).read_bytes()
    if len(raw) > 64_000:
        raise ValueError("reference too large")
    d = json.loads(raw)
    if (d.get("schema"), d.get("policy", {}).get("default")) != ("aether.dock.reference.v1", "reference_only"):
        raise ValueError("unknown schema or unsafe policy")
    _walk(d)
    sources = set(d["sources"])
    for i, c in enumerate(d["command_cards"]):
        _labelled(c, f"command_cards[{i}]", sources)
    if len({c["id"] for c in d["command_cards"]}) != len(d["command_cards"]):
        raise ValueError("duplicate command card id")
    room = d["room"]
    for key in ("entry", "exit", "items"):
        _labelled(room[key], f"room.{key}", sources)
    for group in ("guards", "hazards"):
        for i, g in enumerate(room[group]):
            _labelled(g, f"room.{group}[{i}]", sources)
    for c in d["conflicts"]:
        if len(c["claims"]) < 2 or not c.get("resolve_by"):
            raise ValueError(f"conflict {c.get('id')!r} needs two claims and a way to resolve it")
        for i, claim in enumerate(c["claims"]):
            _labelled(claim, f"conflicts.{c['id']}[{i}]", sources)
    ranks = [q["rank"] for q in d["capture_queue"]]
    if ranks != list(range(1, len(ranks) + 1)):
        raise ValueError("capture queue ranks must be 1..n in order")
    return d


def card(d, ident):
    return next(c for c in d["command_cards"] if c["id"] == ident)
