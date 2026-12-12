"""Offline dry run of the whole story route in data terms.

Walks the knowledge pack's route legs in order with a simulated state (card level, items held, story events done)
and checks, before each leg, that the leg can be played with what the earlier legs provide:

* every stage step is an exit whose `requires` the state meets (the pack validator checks this too);
* every pickup is reachable: the door in front of it opens with the card held, and any event it needs is done;
* every boss on the leg has one of its required items (blocking) and its recommended items (warning);
* every hazard on the leg has at least one counter item held (warning only; most hazards can be walked around);
* whether the stages on the leg have an area model (patrols, observation points, crossings) under
  game-packs/<profile>/areas/ (coverage report only).

Nothing here touches the game. It reads JSON and prints a report; `python dry_run.py` exits non-zero when any
leg is blocked. All facts it reads are as labelled in the pack (nearly all UNVERIFIED reading notes).
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from knowledge import load_pack, unmet_requirements  # noqa: E402

DEFAULT_PROFILE = "mgs1"


@dataclass
class LegReport:
    leg_id: str
    stages: tuple[str, ...]
    card_level: int  # on arrival
    items: tuple[str, ...]  # held on arrival (sorted)
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    modelled: tuple[str, ...] = ()  # stages on the leg that have an area model
    unmodelled: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.blocking


@dataclass
class DryRun:
    legs: list[LegReport]
    stages_on_route: tuple[str, ...]
    areas_modelled: tuple[str, ...]
    final_card_level: int
    final_items: tuple[str, ...]

    @property
    def blocked(self) -> list[LegReport]:
        return [r for r in self.legs if r.blocking]

    @property
    def ok(self) -> bool:
        return not self.blocked

    def summary(self) -> str:
        warn = sum(len(r.warnings) for r in self.legs)
        return (
            f"{len(self.legs)} legs, {len(self.stages_on_route)} distinct stages on the route, "
            f"{len(self.areas_modelled)} with an area model; "
            f"{len(self.blocked)} blocked legs, {warn} warnings; "
            f"final card level {self.final_card_level}, {len(self.final_items)} items held"
        )


def _area_models(profile_dir: Path) -> set[str]:
    out: set[str] = set()
    for f in sorted((profile_dir / "areas").glob("*.json")):
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sid = doc.get("stage")
        if isinstance(sid, str):
            out.add(sid)
    return out


def run(pack: dict[str, Any] | None = None, profile_dir: Path | None = None) -> DryRun:
    profile_dir = profile_dir or ROOT / "game-packs" / DEFAULT_PROFILE
    pack = pack if pack is not None else load_pack(profile_dir / "knowledge")
    stages = {s["id"]: s for s in pack["stages"]["stages"]}
    parent = {sid: (s.get("parent") or sid) for sid, s in stages.items()}
    hazards = {h["id"]: h for h in pack["stages"].get("hazards", [])}
    doors = {d["id"]: d for d in pack["doors"]["doors"]}
    card_by_event: dict[str, int] = {}
    for cs in pack["doors"]["card_sources"]:
        card_by_event[cs["event"]] = max(card_by_event.get(cs["event"], 0), int(cs["level"]))
    items = {i["id"]: i for i in pack["items"]["items"]}
    route = pack["route"]
    bosses_by_event = {b["event_id"]: b for b in route.get("bosses", [])}
    modelled = _area_models(profile_dir)

    held = {iid for iid, it in items.items() if any(loc.get("kind") == "start" for loc in it.get("locations", []))}
    events: set[str] = set()
    card = 0
    reports: list[LegReport] = []
    seen_stages: list[str] = []

    for leg in route["legs"]:
        path = list(leg["stage_path"])
        rep = LegReport(leg["id"], tuple(path), card, tuple(sorted(held)))
        for sid in path:
            if sid not in seen_stages:
                seen_stages.append(sid)
        root_path = {parent.get(s, s) for s in path}
        rep.modelled = tuple(s for s in path if s in modelled or parent.get(s, s) in modelled)
        rep.unmodelled = tuple(s for s in path if s not in rep.modelled)

        picks: dict[str, list[str]] = {}
        for p in leg.get("pickups", []):
            picks.setdefault(p["stage_id"], []).append(p["item_id"])

        def take(sid: str, rep: LegReport = rep, picks: dict = picks, leg: dict = leg, card: int = card) -> None:
            for iid in picks.get(sid, []):
                locs = [
                    loc
                    for loc in items.get(iid, {}).get("locations", [])
                    if parent.get(sid, sid) in {parent.get(s, s) for s in loc.get("stage_ids", [])}
                ]
                reachable = False
                why: list[str] = []
                for loc in locs:
                    need: list[str] = []
                    door = doors.get(loc.get("door_id") or "")
                    if door and door.get("access") == "card" and door.get("card_level") and card < door["card_level"]:
                        need.append(f"card_level>={door['card_level']} for door {door['id']}")
                    ev = (loc.get("requires") or {}).get("event")
                    if ev and ev not in events and ev not in leg.get("completes", []):
                        need.append(f"event:{ev}")
                    if not need:
                        reachable = True
                        break
                    why.extend(need)
                if not locs:
                    rep.blocking.append(f"pickup {iid} at {sid}: the pack lists no location there")
                elif not reachable:
                    rep.blocking.append(f"pickup {iid} at {sid} needs {sorted(set(why))}")
                held.add(iid)

        take(path[0])
        for a, b in zip(path, path[1:], strict=False):
            exits = [e for e in stages.get(a, {}).get("exits", []) if e.get("to") == b]
            if not exits:
                rep.blocking.append(f"{a} -> {b} is not an exit")
            else:
                unmet = min((unmet_requirements(e.get("requires", {}), card, held, events) for e in exits), key=len)
                if unmet:
                    rep.blocking.append(f"{a} -> {b} needs {unmet}")
            take(b)

        for ev in leg.get("completes", []):
            boss = bosses_by_event.get(ev)
            if boss:
                req = boss.get("required_items_any") or []
                if req and not set(req) & held:
                    rep.blocking.append(f"{boss['id']} needs one of {req}")
                missing = [i for i in boss.get("recommended_items") or [] if i not in held]
                if missing:
                    rep.warnings.append(f"{boss['id']}: recommended but not held {missing}")

        for hid in leg.get("hazard_ids", []):
            hz = hazards.get(hid)
            counters = (hz or {}).get("counter_items") or []
            if counters and not set(counters) & held:
                rep.warnings.append(f"hazard {hid}: no counter item held {counters}")
        for hid, hz in hazards.items():
            if hid in leg.get("hazard_ids", []):
                continue
            if {parent.get(s, s) for s in hz.get("stage_ids", [])} & root_path:
                counters = hz.get("counter_items") or []
                if counters and not set(counters) & held:
                    rep.warnings.append(f"hazard {hid} on this leg's stages: no counter item held {counters}")

        for ev in leg.get("completes", []):
            events.add(ev)
            card = max(card, card_by_event.get(ev, 0))
        reports.append(rep)

    return DryRun(
        legs=reports,
        stages_on_route=tuple(seen_stages),
        areas_modelled=tuple(sorted(modelled)),
        final_card_level=card,
        final_items=tuple(sorted(held)),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--profile-dir", type=Path, default=ROOT / "game-packs" / DEFAULT_PROFILE)
    ap.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = ap.parse_args(argv)
    res = run(profile_dir=args.profile_dir)
    if args.json:
        print(
            json.dumps(
                {
                    "summary": res.summary(),
                    "ok": res.ok,
                    "legs": [
                        {
                            "leg": r.leg_id,
                            "stages": r.stages,
                            "card_level_on_arrival": r.card_level,
                            "blocking": r.blocking,
                            "warnings": r.warnings,
                            "modelled": r.modelled,
                        }
                        for r in res.legs
                    ],
                },
                indent=2,
            )
        )
    else:
        for r in res.legs:
            mark = "OK " if r.ok else "BLOCKED"
            cov = f"model {len(r.modelled)}/{len(r.stages)}"
            print(f"{mark} {r.leg_id:28} card {r.card_level}  {cov}  {' > '.join(r.stages)}")
            for b in r.blocking:
                print(f"      blocking: {b}")
            for w in r.warnings:
                print(f"      warning:  {w}")
        print(res.summary())
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
