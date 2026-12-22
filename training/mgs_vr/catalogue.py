"""The VR stage list (stages.json) as rows, in the order a beginner should meet them.

python -m training.mgs_vr.catalogue            # the groups, in training order
python -m training.mgs_vr.catalogue --stages   # all 300 rows
"""

import json
import sys
from dataclasses import dataclass
from pathlib import Path

PATH = Path(__file__).with_name("stages.json")
SCHEMA = "aether.vr-catalogue.v1"
GOALS = {
    "reach_goal", "kill_all_then_goal", "destroy_all_then_goal", "kill_all", "most_in_time", "find_culprit",
    "clear_ten_maps", "destroy_or_kill", "varies",
}  # fmt: skip


@dataclass(frozen=True)
class Stage:
    id: str  # "sneak-none-practice-01"
    group: str
    number: int
    mode: str
    goal: str
    ends_on: tuple
    weapon: str | None
    timed: bool | None
    time_limit_s: int | None  # None: read time_limit_note, it is either "none" or "unknown"
    time_limit_note: str
    skill: str
    order: int
    sources: tuple


def load(path=PATH):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = check(doc)
    if problems:
        raise ValueError("; ".join(problems))
    return doc


def check(doc):
    """Everything wrong with a catalogue, in words."""
    bad = [] if doc.get("schema") == SCHEMA else [f"unknown schema {doc.get('schema')!r}"]
    totals, ids, orders = {}, set(), set()
    for g in doc.get("groups", ()):
        totals[g["mode"]] = totals.get(g["mode"], 0) + g["stages"]
        if g["id"] in ids or g["order"] in orders:
            bad.append(f"{g['id']}: id or order used twice")
        ids.add(g["id"])
        orders.add(g["order"])
        if g["goal"] not in GOALS:
            bad.append(f"{g['id']}: unknown goal {g['goal']!r}")
        if not g["sources"] or set(g["sources"]) - set(doc["sources"]):
            bad.append(f"{g['id']}: every row needs a listed source")
        if g["time_limit_s"] is None and not g["time_limit_note"]:
            bad.append(f"{g['id']}: say 'none' or 'unknown' when there is no limit")
    if totals != doc.get("mode_totals") or sum(totals.values()) != doc.get("total"):
        bad.append(f"stage counts {totals} do not add up to {doc.get('mode_totals')}")
    return bad


def stages(doc=None):
    doc = doc or load()
    return [
        Stage(
            f"{g['id']}-{n:02d}", g["id"], n, g["mode"], g["goal"], tuple(g["ends_on"]), g["weapon"], g["timed"],
            g["time_limit_s"], g["time_limit_note"], g["skill"], g["order"], tuple(g["sources"]),
        )
        for g in sorted(doc["groups"], key=lambda g: g["order"])
        for n in range(1, g["stages"] + 1)
    ]  # fmt: skip


def main(argv=None):
    doc = load()
    if "--stages" in (sys.argv[1:] if argv is None else argv):
        for s in stages(doc):
            print(f"{s.id:32} {s.goal:22} {s.weapon or '-':9} {s.skill}")
        return
    for g in doc["groups"]:
        limit = f"{g['time_limit_s']} s" if g["time_limit_s"] else g["time_limit_note"].split(":")[0]
        print(f"{g['order']:4} {g['name']:34} {g['stages']:3}  {g['goal']:22} limit: {limit}")


if __name__ == "__main__":
    main()
