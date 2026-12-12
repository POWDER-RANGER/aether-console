"""Per-run model record, saved outside the console and platform folders.

Every bot run states which model(s) it loaded and how (or that it loaded none), so later runs on the
same game can compare model mixes. Records go to AETHER_RUN_RECORDS, else
%LOCALAPPDATA%/AetherRunRecords on Windows, else ~/.local/share/aether-run-records. A target inside
the repository is refused, so records and recordings never end up committed.
"""

import json
import os
import platform
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ModelUse:
    role: str  # e.g. reflex, supervisor, perception
    name: str  # e.g. qwen2.5vl:7b, or "none"
    backend: str  # ollama, nitrogen-server, local, none
    options: dict = field(default_factory=dict)  # num_ctx, keep_alive, device...
    load_s: float | None = None


def default_root(env=os.environ):
    if env.get("AETHER_RUN_RECORDS"):
        return Path(env["AETHER_RUN_RECORDS"])
    if env.get("LOCALAPPDATA"):
        return Path(env["LOCALAPPDATA"]) / "AetherRunRecords"
    return Path.home() / ".local" / "share" / "aether-run-records"


def write_record(game, runner, models, outcome, *, root=None, extra=None, clock=time.time):
    if not models:
        raise ValueError("state the models used; pass ModelUse(role, 'none', 'none') for a run without one")
    root = Path(root or default_root()).resolve()
    if root == REPO or REPO in root.parents:
        raise ValueError("run records must be stored outside the repository")
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(clock()))
    record = {
        "schema": "aether.run-record.v1",
        "utc": stamp,
        "game": game,
        "runner": runner,
        "models": [asdict(m) for m in models],
        "outcome": outcome,
        "host": {"system": platform.system(), "python": platform.python_version()},
        **({"extra": extra} if extra else {}),
    }
    folder = root / game
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stamp}-{runner}.json"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"{stamp}-{runner}-{n}.json"
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return path


def compare(root, game):
    """Outcome counts per model mix for one game, from the saved records."""
    table = {}
    for p in sorted((Path(root) / game).glob("*.json")):
        r = json.loads(p.read_text(encoding="utf-8"))
        mix = " + ".join(sorted(f"{m['role']}={m['name']}" for m in r["models"]))
        table.setdefault(mix, {}).setdefault(r["outcome"], 0)
        table[mix][r["outcome"]] += 1
    return table
