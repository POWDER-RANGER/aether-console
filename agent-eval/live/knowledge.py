"""Validated, machine-readable knowledge pack for profile mgs1 (stages, doors, items, route, combat facts).

PURE module: it only reads the shipped JSON files under game-packs/mgs1/knowledge/. It never sends a key,
never reads a clock and never touches the game. Everything it returns is evidence-labelled; nearly all of it is
UNVERIFIED (read from walkthroughs and notes, not seen in the live game). Use it to decide WHERE to go and WHAT
is needed, then confirm against live telemetry.

Public API (see also game-packs/mgs1/knowledge/README.md):
    load_knowledge(path=None, *, validate=True) -> Knowledge        (cached for the default path)
    validate_pack(pack, banned=()) -> list[str]                      (empty list = valid)
    next_objective(stage_id, inventory) -> Objective | None
    doors_requiring(level) -> list[Door]
    items_in(stage_id) -> list[ItemPlacement]
    route_after(stage_id) -> list[Leg]
"""

from __future__ import annotations

import json
import re
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from numbers import Integral, Real
from pathlib import Path
from types import MappingProxyType
from typing import Any

ALLOWED_EVIDENCE = frozenset({"VERIFIED", "PARTIALLY VERIFIED", "UNVERIFIED", "FAILED", "BLOCKED", "NOT IMPLEMENTED"})
CARD_LEVELS = tuple(range(1, 8))
STAGE_KINDS = frozenset({"play", "cutscene", "variant", "overlay_red"})
DOOR_ACCESS = frozenset({"card", "open", "remote_call", "c4_wall", "broken_lock", "frozen_c4", "unknown"})
LOCATION_KINDS = frozenset({"start", "pickup", "conditional", "ammo", "reward", "hazard", "ending_reward"})
ITEM_TYPES = frozenset({"weapon", "item", "equipment", "key", "keycard", "ng_plus"})
REQUIRE_KEYS = frozenset({"card_level", "item", "any_item", "event"})
EVENT_KINDS = frozenset({"story", "boss", "codec", "choice"})
SCHEMAS = {
    "stages": "aether.knowledge.stages.v1",
    "doors": "aether.knowledge.doors.v1",
    "items": "aether.knowledge.items.v1",
    "route": "aether.knowledge.route.v1",
    "combat": "aether.knowledge.combat_facts.v1",
}
FILES = {
    "stages": "stages.json",
    "doors": "doors.json",
    "items": "items.json",
    "route": "route.json",
    "combat": "combat-facts.json",
}
PACK_DIR = Path(__file__).resolve().parents[2] / "game-packs" / "mgs1" / "knowledge"
WEAPON_INDEX_RANGE = range(0, 10)
ITEM_INDEX_RANGE = range(0, 24)


class KnowledgeError(ValueError):
    """Raised when the pack fails validation; .problems lists every problem found."""

    def __init__(self, problems: list[str]):
        self.problems = list(problems)
        shown = "; ".join(self.problems[:8])
        more = f" (+{len(self.problems) - 8} more)" if len(self.problems) > 8 else ""
        super().__init__(f"{len(self.problems)} knowledge problem(s): {shown}{more}")


# --------------------------------------------------------------------------------------------- data classes


@dataclass(frozen=True)
class Inventory:
    """What the caller knows about the player. card_level comes from the card memory field (0 = none)."""

    card_level: int = 0
    items: frozenset[str] = frozenset()
    events: frozenset[str] = frozenset()

    @classmethod
    def coerce(cls, obj: Any) -> Inventory:
        """Accept an Inventory, None, or a mapping with card_level / items (ids or id->count) / events."""
        if isinstance(obj, Inventory):
            return obj
        if obj is None:
            return cls()
        if not isinstance(obj, Mapping):
            raise TypeError(f"inventory must be Inventory, Mapping or None, not {type(obj).__name__}")
        items = obj.get("items") or ()
        if isinstance(items, Mapping):
            for k, v in items.items():
                if not isinstance(k, str) or isinstance(v, bool) or not isinstance(v, (int, float, Real)):
                    raise TypeError(f"inventory item counts must be numbers keyed by id, got {k!r}: {v!r}")
            items = [k for k, v in items.items() if v > 0]
        events = obj.get("events") or ()
        for name, seq in (("items", items), ("events", events)):
            if isinstance(seq, (str, bytes)) or not isinstance(seq, Iterable):
                raise TypeError(f"inventory {name} must be a collection of ids, not {type(seq).__name__}")
        items, events = list(items), list(events)
        if not all(isinstance(x, str) for x in items + events):
            raise TypeError("inventory items and events must be string ids")
        level = obj.get("card_level") or 0
        if isinstance(level, bool) or not isinstance(level, Integral):
            raise TypeError(f"inventory card_level must be an int, not {level!r}")
        if level < 0:
            raise ValueError(f"inventory card_level must be >= 0, not {level!r}")
        return cls(int(level), frozenset(items), frozenset(events))


@dataclass(frozen=True)
class Door:
    id: str
    area: str
    stage_ids: tuple[str, ...]
    description: str
    access: str
    card_level: int | None
    card_level_alternatives: tuple[int, ...]
    behind: tuple[tuple[str, int], ...]  # (item_id, quantity)
    evidence: str


@dataclass(frozen=True)
class ItemPlacement:
    item_id: str
    name: str
    stage_ids: tuple[str, ...]
    where: str
    kind: str
    door_id: str | None
    card_level: int | None  # level of the door in front of it, if known
    quantity: int | None
    requires_event: str | None
    evidence: str


@dataclass(frozen=True)
class Leg:
    id: str
    stage_path: tuple[str, ...]
    objective: str
    pickups: tuple[tuple[str, str], ...]  # (item_id, stage_id)
    completes: tuple[str, ...]
    done_when_item: str | None
    door_ids: tuple[str, ...]
    hazard_ids: tuple[str, ...]
    codec_ids: tuple[str, ...]
    backtrack: bool
    optional: str
    notes: str
    evidence: str


@dataclass(frozen=True)
class Objective:
    leg_id: str
    objective: str
    stage_id: str  # the stage id the caller passed
    canonical_stage: str  # its root stage id (variants map to their parent)
    next_stage: str | None  # next stage along the leg (or the first step back onto the route); None = stay here
    via: str  # how to take that step (from the stage graph), "" if none
    blocked_by: tuple[str, ...]  # unmet requirements of that step, e.g. "card_level>=6"
    unblock_legs: tuple[str, ...]  # ids of earlier route legs that provide what blocked_by lacks (best effort)
    backtrack: bool
    off_route: bool  # True when stage_id is not on the active leg; next_stage heads back to it
    hazard_ids: tuple[str, ...]  # hazards at the current stage
    codec_ids: tuple[str, ...]
    pickups_here: tuple[str, ...]  # item ids this leg expects to be picked up at the current stage
    evidence: str
    unknown_stage: bool = False  # True when stage_id is None/empty/not in the stage graph: position unknown


# --------------------------------------------------------------------------------------------- requirement logic


def unmet_requirements(
    req: Mapping[str, Any], card_level: int, items: Iterable[str], events: Iterable[str]
) -> list[str]:
    """Return the parts of an exit's `requires` that the given state does not meet (empty list = passable)."""
    items, events = set(items), set(events)
    out: list[str] = []
    lv = req.get("card_level")
    if lv is not None and card_level < lv:
        out.append(f"card_level>={lv}")
    item = req.get("item")
    if item is not None and item not in items:
        out.append(f"item:{item}")
    any_item = req.get("any_item")
    if any_item and not (set(any_item) & items):
        out.append("any_item:" + "|".join(any_item))
    event = req.get("event")
    if event is not None and event not in events:
        out.append(f"event:{event}")
    return out


# --------------------------------------------------------------------------------------------- validation


def _walk_evidence(obj: Any, where: str, problems: list[str]) -> None:
    if isinstance(obj, dict):
        if "evidence" in obj and obj["evidence"] not in ALLOWED_EVIDENCE:
            problems.append(f"{where}: bad evidence label {obj['evidence']!r}")
        for k, v in obj.items():
            _walk_evidence(v, f"{where}.{k}", problems)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            _walk_evidence(v, f"{where}[{i}]", problems)


def _strings(obj: Any) -> Iterable[str]:
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _strings(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _strings(v)


def _need_evidence(records: Any, where: str, problems: list[str]) -> None:
    for i, r in enumerate(records if isinstance(records, list) else []):
        if not isinstance(r, dict) or "evidence" not in r:
            problems.append(f"{where}[{i}]: record has no evidence label")


def _unique_ids(records: Any, where: str, problems: list[str]) -> dict[str, dict]:
    seen: dict[str, dict] = {}
    if not isinstance(records, list):
        problems.append(f"{where}: expected a list")
        return seen
    for i, r in enumerate(records):
        rid = r.get("id") if isinstance(r, dict) else None
        if not isinstance(rid, str) or not rid:
            problems.append(f"{where}[{i}]: missing id")
        elif rid in seen:
            problems.append(f"{where}: duplicate id {rid!r}")
        else:
            seen[rid] = r
    return seen


def _check_requires(req: Any, where: str, item_ids: set[str], event_ids: set[str], problems: list[str]) -> None:
    if not isinstance(req, dict):
        problems.append(f"{where}: requires must be an object")
        return
    for k, v in req.items():
        if k not in REQUIRE_KEYS:
            problems.append(f"{where}: unknown requires key {k!r}")
        elif k == "card_level" and not _is_level(v):
            problems.append(f"{where}: card level {v!r} is not in 1..7")
        elif k == "item" and v not in item_ids:
            problems.append(f"{where}: unknown item {v!r}")
        elif k == "any_item":
            if not isinstance(v, list) or not v or any(x not in item_ids for x in v):
                problems.append(f"{where}: any_item must list known item ids")
        elif k == "event" and v not in event_ids:
            problems.append(f"{where}: unknown event {v!r}")


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _need_str(rec: Mapping[str, Any], key: str, where: str, problems: list[str]) -> None:
    """Require rec[key] to be a non-empty string (from_pack / the query helpers index it directly)."""
    v = rec.get(key)
    if not isinstance(v, str) or not v:
        problems.append(f"{where}: {key} is missing or not a non-empty string")


def _is_level(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v in CARD_LEVELS


def _canonical(stage_by_id: Mapping[str, dict], sid: str) -> str:
    """Root of the parent chain (cycle-safe)."""
    seen: set[str] = set()
    while sid in stage_by_id and stage_by_id[sid].get("parent") and sid not in seen:
        seen.add(sid)
        sid = stage_by_id[sid]["parent"]
    return sid


def _check_schemas(pack: Mapping[str, Any], problems: list[str]) -> None:
    for key, schema in SCHEMAS.items():
        doc = pack.get(key)
        if not isinstance(doc, dict):
            problems.append(f"{key}: file missing or not an object")
        elif doc.get("_schema") != schema:
            problems.append(f"{key}: _schema is {doc.get('_schema')!r}, expected {schema!r}")
        elif key != "combat" and doc.get("profile") != "mgs1":
            problems.append(f"{key}: profile must be 'mgs1'")


def _check_shapes(pack: Mapping[str, Any], problems: list[str]) -> None:
    """Container-type checks so the real validator can iterate safely (a wrong type becomes a problem)."""

    def lst(doc: Any, key: str, where: str, of: type = dict, required: bool = False) -> list:
        v = doc.get(key)
        if v is None:
            if required:
                problems.append(f"{where}.{key}: missing")
            return []
        if not isinstance(v, list):
            problems.append(f"{where}.{key}: expected a list, got {type(v).__name__}")
            return []
        out = []
        for i, x in enumerate(v):
            if isinstance(x, of):
                out.append(x)
            else:
                problems.append(f"{where}.{key}[{i}]: expected {of.__name__}, got {type(x).__name__}")
        return out

    def dct(doc: Any, key: str, where: str) -> dict:
        v = doc.get(key)
        if v is None:
            return {}
        if not isinstance(v, dict):
            problems.append(f"{where}.{key}: expected an object, got {type(v).__name__}")
            return {}
        return v

    for rec in lst(pack["stages"], "stages", "stages", required=True):
        w = f"stages.{rec.get('id')}"
        for ex in lst(rec, "exits", w):
            dct(ex, "requires", w + ".exits")
        lst(rec, "hazards", w, str)
    for h in lst(pack["stages"], "hazards", "stages", required=True):
        lst(h, "stage_ids", f"stages.hazards.{h.get('id')}", str)
        lst(h, "counter_items", f"stages.hazards.{h.get('id')}", str)
    for it in lst(pack["items"], "items", "items", required=True):
        dct(it, "memory", f"items.{it.get('id')}")
        for loc in lst(it, "locations", f"items.{it.get('id')}"):
            lst(loc, "stage_ids", f"items.{it.get('id')}.locations", str)
            if loc.get("requires") is not None:
                dct(loc, "requires", f"items.{it.get('id')}.locations")
    for d in lst(pack["doors"], "doors", "doors", required=True):
        w = f"doors.{d.get('id')}"
        lst(d, "stage_ids", w, str)
        lst(d, "card_level_alternatives", w, int)
        lst(d, "behind", w)
    for cs in lst(pack["doors"], "card_sources", "doors", required=True):
        lst(cs, "stage_ids", "doors.card_sources", str)
    rd = pack["route"]
    for name in ("events", "bosses", "codec"):
        lst(rd, name, "route", required=True)
    for b in lst(rd, "bosses", "route"):
        lst(b, "required_items_any", "route.bosses", str)
        lst(b, "recommended_items", "route.bosses", str)
    for lg in lst(rd, "legs", "route", required=True):
        w = f"route.legs.{lg.get('id')}"
        lst(lg, "stage_path", w, str)
        for k in ("door_ids", "hazard_ids", "codec_ids", "completes"):
            lst(lg, k, w, str)
        lst(lg, "pickups", w)
    for rec in lst(rd, "stage_implied_events", "route"):
        lst(rec, "event_ids", "route.stage_implied_events", str)
    cd = pack["combat"]
    for key in ("facts", "mechanics", "ammo_caps"):
        lst(cd, key, "combat")
    for row in lst(cd, "ammo_caps", "combat"):
        dct(row, "caps", "combat.ammo_caps")


def validate_pack(pack: Mapping[str, Any], banned: Iterable[str] = ()) -> list[str]:
    """Validate a loaded pack {stages, doors, items, route, combat: dict}. Returns a list of problems.

    Never raises on malformed input: wrong container types are reported as problems, and anything the shape
    checks do not anticipate is caught and reported as one "malformed structure" problem.
    """
    problems: list[str] = []
    try:
        _check_schemas(pack, problems)
        if problems:
            return problems
        _check_shapes(pack, problems)
        if problems:
            return problems
        return _validate_pack(pack, banned)
    except (AttributeError, TypeError, KeyError, ValueError, IndexError) as exc:
        problems.append(f"malformed structure: {type(exc).__name__}: {exc}")
        return problems


def _validate_pack(pack: Mapping[str, Any], banned: Iterable[str] = ()) -> list[str]:
    """Validator body; see validate_pack. Assumes the container types were checked by _check_shapes.

    `banned` is a list of words that must not appear anywhere in the pack's text (case-insensitive,
    whole-word); the repo test builds that list so this module carries no banned words itself.
    """
    problems: list[str] = []
    stages_doc, doors_doc, items_doc, route_doc, combat_doc = (
        pack[k] for k in ("stages", "doors", "items", "route", "combat")
    )

    for key in SCHEMAS:
        _walk_evidence(pack[key], key, problems)
    banned_re = [re.compile(rf"(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])", re.I) for w in banned if w]
    if banned_re:
        for key in SCHEMAS:
            for s in _strings(pack[key]):
                for rx in banned_re:
                    if rx.search(s):
                        problems.append(f"{key}: banned word {rx.pattern!r} found in {s[:60]!r}")

    # ---- items
    items = _unique_ids(items_doc.get("items"), "items.items", problems)
    _need_evidence(items_doc.get("items"), "items.items", problems)
    slots: set[tuple[str, int]] = set()
    for iid, it in items.items():
        if it.get("type") not in ITEM_TYPES:
            problems.append(f"items.{iid}: bad type {it.get('type')!r}")
        mem = it.get("memory") or {}
        kind, idx = mem.get("kind"), mem.get("index")
        rng = WEAPON_INDEX_RANGE if kind == "weapon" else ITEM_INDEX_RANGE if kind == "item" else None
        if rng is None or not isinstance(idx, int) or idx not in rng:
            problems.append(f"items.{iid}: bad memory slot {mem!r}")
        elif (kind, idx) in slots:
            problems.append(f"items.{iid}: memory slot {(kind, idx)} used twice")
        else:
            slots.add((kind, idx))
        _need_str(it, "name", f"items.{iid}", problems)
        _need_evidence(it.get("locations", []), f"items.{iid}.locations", problems)
    item_ids = set(items)

    # ---- route events/bosses/codec (needed to resolve references)
    events = _unique_ids(route_doc.get("events"), "route.events", problems)
    bosses = _unique_ids(route_doc.get("bosses"), "route.bosses", problems)
    codec = _unique_ids(route_doc.get("codec"), "route.codec", problems)
    _unique_ids(route_doc.get("legs"), "route.legs", problems)
    for name in ("events", "bosses", "codec", "legs"):
        _need_evidence(route_doc.get(name), f"route.{name}", problems)
    event_ids = set(events)
    for eid, e in events.items():
        if e.get("kind") not in EVENT_KINDS:
            problems.append(f"route.events.{eid}: bad kind {e.get('kind')!r}")
    for bid, b in bosses.items():
        if b.get("event_id") not in event_ids:
            problems.append(f"route.bosses.{bid}: unknown event {b.get('event_id')!r}")
        for ref in list(b.get("required_items_any", [])) + list(b.get("recommended_items", [])):
            if ref not in item_ids:
                problems.append(f"route.bosses.{bid}: unknown item {ref!r}")

    # ---- stages
    stages = _unique_ids(stages_doc.get("stages"), "stages.stages", problems)
    _need_evidence(stages_doc.get("stages"), "stages.stages", problems)
    start = stages_doc.get("start_stage")
    if start not in stages:
        problems.append(f"stages: start_stage {start!r} is not a stage")
    hazards = _unique_ids(stages_doc.get("hazards"), "stages.hazards", problems)
    _need_evidence(stages_doc.get("hazards"), "stages.hazards", problems)
    for sid, st in stages.items():
        if st.get("kind") not in STAGE_KINDS:
            problems.append(f"stages.{sid}: bad kind {st.get('kind')!r}")
        parent = st.get("parent")
        if parent is not None and parent not in stages:
            problems.append(f"stages.{sid}: unknown parent {parent!r}")
        # parent chain must end (no cycle)
        seen, cur = {sid}, parent
        while cur in stages:
            if cur in seen:
                problems.append(f"stages.{sid}: parent chain is a cycle")
                break
            seen.add(cur)
            cur = stages[cur].get("parent")
        _need_evidence(st.get("exits", []), f"stages.{sid}.exits", problems)
        for j, ex in enumerate(st.get("exits", [])):
            if ex.get("to") not in stages:
                problems.append(f"stages.{sid}.exits[{j}]: unknown target {ex.get('to')!r}")
            _check_requires(ex.get("requires", {}), f"stages.{sid}.exits[{j}]", item_ids, event_ids, problems)
        for h in st.get("hazards", []):
            if h not in hazards:
                problems.append(f"stages.{sid}: unknown hazard {h!r}")
    for hid, h in hazards.items():
        for sid in h.get("stage_ids", []):
            if sid not in stages:
                problems.append(f"stages.hazards.{hid}: unknown stage {sid!r}")
        for iid in h.get("counter_items", []):
            if iid not in item_ids:
                problems.append(f"stages.hazards.{hid}: unknown item {iid!r}")
    # connectivity from the start stage (structure only; requires are checked by the route walk)
    if start in stages:
        seen_s = {start}
        dq = deque([start])
        while dq:
            cur = dq.popleft()
            for ex in stages[cur].get("exits", []):
                to = ex.get("to")
                if to in stages and to not in seen_s:
                    seen_s.add(to)
                    dq.append(to)
        for sid, st in stages.items():
            if st.get("kind") != "overlay_red" and sid not in seen_s:
                problems.append(f"stages: {sid} is not reachable from the start stage {start}")

    # ---- items: cross references
    for iid, it in items.items():
        for j, loc in enumerate(it.get("locations", [])):
            w = f"items.{iid}.locations[{j}]"
            if loc.get("kind") not in LOCATION_KINDS:
                problems.append(f"{w}: bad kind {loc.get('kind')!r}")
            if not isinstance(loc.get("stage_ids"), list):
                problems.append(f"{w}: stage_ids is missing or not a list")
            qty = loc.get("quantity")
            if qty is not None and not _is_int(qty):
                problems.append(f"{w}: quantity {qty!r} is not an int")
            for sid in loc.get("stage_ids", []):
                if sid not in stages:
                    problems.append(f"{w}: unknown stage {sid!r}")
            req = loc.get("requires")
            if req is not None:
                _check_requires(req, w, item_ids, event_ids, problems)

    # ---- doors
    doors = _unique_ids(doors_doc.get("doors"), "doors.doors", problems)
    _need_evidence(doors_doc.get("doors"), "doors.doors", problems)
    for did, d in doors.items():
        _need_str(d, "area", f"doors.{did}", problems)
        _need_str(d, "description", f"doors.{did}", problems)
        if "card_level" not in d:
            problems.append(f"doors.{did}: card_level key is missing (use null when unknown)")
        if d.get("access") not in DOOR_ACCESS:
            problems.append(f"doors.{did}: bad access {d.get('access')!r}")
        lv = d.get("card_level")
        if lv is not None and not _is_level(lv):
            problems.append(f"doors.{did}: card level {lv!r} is not in 1..7")
        if d.get("access") == "card" and lv is None:
            problems.append(f"doors.{did}: access is card but card_level is null")
        for a in d.get("card_level_alternatives", []):
            if not _is_level(a):
                problems.append(f"doors.{did}: alternative level {a!r} is not in 1..7")
        sids = d.get("stage_ids", [])
        if not sids:
            problems.append(f"doors.{did}: no stage_ids")
        for sid in sids:
            if sid not in stages:
                problems.append(f"doors.{did}: unknown stage {sid!r}")
        for b in d.get("behind", []):
            if b.get("item_id") not in item_ids:
                problems.append(f"doors.{did}: unknown item {b.get('item_id')!r}")
            if "quantity" in b and not _is_int(b["quantity"]):
                problems.append(f"doors.{did}: behind quantity {b['quantity']!r} is not an int")
    levels_seen: dict[int, str] = {}
    sources = doors_doc.get("card_sources", [])
    _need_evidence(sources, "doors.card_sources", problems)
    for i, cs in enumerate(sources):
        w = f"doors.card_sources[{i}]"
        lv = cs.get("level")
        if not _is_level(lv):
            problems.append(f"{w}: card level {lv!r} is not in 1..7")
        elif lv in levels_seen:
            problems.append(f"{w}: card level {lv} has two sources")
        else:
            levels_seen[lv] = cs.get("event")
        for sid in cs.get("stage_ids", []):
            if sid not in stages:
                problems.append(f"{w}: unknown stage {sid!r}")
        if cs.get("event") not in event_ids:
            problems.append(f"{w}: unknown event {cs.get('event')!r}")
        if cs.get("boss_id") is not None and cs["boss_id"] not in bosses:
            problems.append(f"{w}: unknown boss {cs['boss_id']!r}")
    missing = [lv for lv in CARD_LEVELS if lv not in levels_seen]
    if missing:
        problems.append(f"doors.card_sources: no source for card level(s) {missing}")
    # item locations: door must exist and share a stage family with the location
    for iid, it in items.items():
        for j, loc in enumerate(it.get("locations", [])):
            did = loc.get("door_id")
            if did is None:
                continue
            w = f"items.{iid}.locations[{j}]"
            if did not in doors:
                problems.append(f"{w}: unknown door {did!r}")
                continue
            loc_roots = {_canonical(stages, s) for s in loc.get("stage_ids", [])}
            door_roots = {_canonical(stages, s) for s in doors[did].get("stage_ids", [])}
            if not loc_roots & door_roots:
                problems.append(
                    f"{w}: stages {sorted(loc_roots)} do not overlap door {did} stages {sorted(door_roots)}"
                )

    # ---- combat facts
    _unique_ids(combat_doc.get("facts"), "combat.facts", problems)
    _need_evidence(combat_doc.get("facts"), "combat.facts", problems)
    _unique_ids(combat_doc.get("mechanics"), "combat.mechanics", problems)
    _need_evidence(combat_doc.get("mechanics"), "combat.mechanics", problems)
    _unique_ids(combat_doc.get("ammo_caps"), "combat.ammo_caps", problems)
    _need_evidence(combat_doc.get("ammo_caps"), "combat.ammo_caps", problems)
    for i, row in enumerate(combat_doc.get("ammo_caps", [])):
        if "after_event" not in row:
            problems.append(f"combat.ammo_caps[{i}]: missing after_event (use null for the base row)")
        elif row["after_event"] is not None and row["after_event"] not in event_ids:
            problems.append(f"combat.ammo_caps[{i}]: unknown event {row['after_event']!r}")
        for iid, cap in row.get("caps", {}).items():
            if iid not in item_ids:
                problems.append(f"combat.ammo_caps[{i}]: unknown item {iid!r}")
            if not _is_int(cap):
                problems.append(f"combat.ammo_caps[{i}]: cap for {iid!r} is {cap!r}, not an int")

    # ---- route
    _validate_route(route_doc, stages, doors, items, hazards, events, codec, levels_seen, start, problems)
    return problems


def _validate_route(route_doc, stages, doors, items, hazards, events, codec, card_events, start, problems) -> None:
    legs = route_doc.get("legs", [])
    if route_doc.get("start_stage") != start:
        problems.append("route: start_stage differs from stages.start_stage")
    completed: dict[str, str] = {}
    state_items = {
        iid for iid, it in items.items() if any(loc.get("kind") == "start" for loc in it.get("locations", []))
    }
    state_events: set[str] = set()
    card_level = 0
    prev_end: str | None = start
    for leg in legs:
        lid = leg.get("id", "?")
        path = leg.get("stage_path") or []
        w = f"route.legs.{lid}"
        _need_str(leg, "objective", w, problems)
        if not path:
            problems.append(f"{w}: empty stage_path")
            continue
        bad_path = False
        for sid in path:
            if sid not in stages:
                problems.append(f"{w}: unknown stage {sid!r}")
                bad_path = True
        if bad_path:
            prev_end = None
            continue
        if prev_end is not None and path[0] != prev_end:
            problems.append(f"{w}: starts at {path[0]} but the previous leg ended at {prev_end}")
        for ref, pool, label in (
            (leg.get("door_ids", []), doors, "door"),
            (leg.get("hazard_ids", []), hazards, "hazard"),
            (leg.get("codec_ids", []), codec, "codec"),
            (leg.get("completes", []), events, "event"),
        ):
            for r in ref:
                if r not in pool:
                    problems.append(f"{w}: unknown {label} {r!r}")
        dwi = leg.get("done_when_item")
        if dwi is not None and dwi not in items:
            problems.append(f"{w}: unknown done_when_item {dwi!r}")
        for ev_id in leg.get("completes", []):
            if ev_id in completed:
                problems.append(f"{w}: event {ev_id} already completed by {completed[ev_id]}")
            completed[ev_id] = lid
        pick_at: dict[str, list[str]] = {}
        for p in leg.get("pickups", []):
            iid, sid = p.get("item_id"), p.get("stage_id")
            if iid not in items:
                problems.append(f"{w}: pickup of unknown item {iid!r}")
                continue
            if sid not in path:
                problems.append(f"{w}: pickup {iid} at {sid} which is not on the leg path")
                continue
            locs = items[iid].get("locations", [])
            roots = {_canonical(stages, s) for loc in locs for s in loc.get("stage_ids", [])}
            if _canonical(stages, sid) not in roots:
                problems.append(f"{w}: items.json has no location of {iid} at {sid}")
            pick_at.setdefault(sid, []).append(iid)
        # walk the path: every consecutive pair must be an exit whose requirements the state meets
        state_items |= set(pick_at.get(path[0], []))
        for a, b in zip(path, path[1:], strict=False):
            exits = [e for e in stages[a].get("exits", []) if e.get("to") == b]
            if not exits:
                problems.append(f"{w}: {a} -> {b} is not an exit in stages.json")
            else:
                unmet = min(
                    (unmet_requirements(e.get("requires", {}), card_level, state_items, state_events) for e in exits),
                    key=len,
                )
                if unmet:
                    problems.append(f"{w}: step {a} -> {b} needs {unmet} which earlier legs do not provide")
            state_items |= set(pick_at.get(b, []))
        for ev_id in leg.get("completes", []):
            state_events.add(ev_id)
            if ev_id in card_events.values():
                card_level = max(card_level, *[lv for lv, e in card_events.items() if e == ev_id])
        prev_end = path[-1]
    implied = route_doc.get("stage_implied_events", [])
    _need_evidence(implied, "route.stage_implied_events", problems)
    for i, rec in enumerate(implied):
        if not isinstance(rec.get("event_ids"), list):
            problems.append(f"route.stage_implied_events[{i}]: event_ids is missing or not a list")
        if rec.get("stage_id") not in stages:
            problems.append(f"route.stage_implied_events[{i}]: unknown stage {rec.get('stage_id')!r}")
        for e in rec.get("event_ids", []):
            if e not in events:
                problems.append(f"route.stage_implied_events[{i}]: unknown event {e!r}")
    for ev_id in events:
        if ev_id not in completed:
            problems.append(f"route: event {ev_id} is not completed by any leg")


# --------------------------------------------------------------------------------------------- the pack


@dataclass
class Knowledge:
    """Loaded, validated pack with query helpers. Build with load_knowledge() or Knowledge.from_pack().

    The top-level maps are read-only views (MappingProxyType), so a caller cannot add or drop a stage/item in
    the cached shared instance. The records inside them are plain dicts: treat them as read-only too.
    """

    stages: Mapping[str, dict]
    doors: Mapping[str, Door]
    items: Mapping[str, dict]
    events: Mapping[str, dict]
    bosses: Mapping[str, dict]
    codec: Mapping[str, dict]
    hazards: Mapping[str, dict]
    legs: tuple[Leg, ...]
    card_sources: tuple[dict, ...]
    combat: Mapping[str, Any]
    start_stage: str
    stage_implied: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    raw: dict = field(repr=False, default_factory=dict)

    # -- construction
    @classmethod
    def from_pack(cls, pack: Mapping[str, Any], *, validate: bool = True, banned: Iterable[str] = ()) -> Knowledge:
        if validate:
            problems = validate_pack(pack, banned)
            if problems:
                raise KnowledgeError(problems)
        try:
            return cls._build(pack)
        except (KeyError, TypeError, AttributeError) as exc:
            # only reachable with validate=False or a field the validator does not know about
            raise KnowledgeError([f"malformed pack: {type(exc).__name__}: {exc}"]) from exc

    @classmethod
    def _build(cls, pack: Mapping[str, Any]) -> Knowledge:
        stages_doc, doors_doc, items_doc, route_doc, combat_doc = (
            pack[k] for k in ("stages", "doors", "items", "route", "combat")
        )
        doors = {
            d["id"]: Door(
                d["id"],
                d["area"],
                tuple(d["stage_ids"]),
                d["description"],
                d["access"],
                d["card_level"],
                tuple(d.get("card_level_alternatives", ())),
                tuple((b["item_id"], b.get("quantity", 1)) for b in d.get("behind", [])),
                d["evidence"],
            )
            for d in doors_doc["doors"]
        }
        legs = tuple(
            Leg(
                lg["id"],
                tuple(lg["stage_path"]),
                lg["objective"],
                tuple((p["item_id"], p["stage_id"]) for p in lg.get("pickups", [])),
                tuple(lg.get("completes", [])),
                lg.get("done_when_item"),
                tuple(lg.get("door_ids", [])),
                tuple(lg.get("hazard_ids", [])),
                tuple(lg.get("codec_ids", [])),
                bool(lg.get("backtrack")),
                lg.get("optional", ""),
                lg.get("notes", ""),
                lg["evidence"],
            )
            for lg in route_doc["legs"]
        )
        ro = MappingProxyType
        return cls(
            stages=ro({s["id"]: s for s in stages_doc["stages"]}),
            doors=ro(doors),
            items=ro({i["id"]: i for i in items_doc["items"]}),
            events=ro({e["id"]: e for e in route_doc["events"]}),
            bosses=ro({b["id"]: b for b in route_doc["bosses"]}),
            codec=ro({c["id"]: c for c in route_doc["codec"]}),
            hazards=ro({h["id"]: h for h in stages_doc["hazards"]}),
            legs=legs,
            card_sources=tuple(doors_doc["card_sources"]),
            combat=ro(dict(combat_doc)),
            start_stage=stages_doc["start_stage"],
            stage_implied=ro({r["stage_id"]: tuple(r["event_ids"]) for r in route_doc.get("stage_implied_events", [])}),
            raw=dict(pack),
        )

    # -- stage graph
    def canonical(self, stage_id: str) -> str:
        """Root stage of a variant/cutscene (s02c -> s02a, d00a -> s00a); unknown ids come back unchanged."""
        return _canonical(self.stages, stage_id)

    def exits_from(self, stage_id: str) -> list[dict]:
        st = self.stages.get(stage_id)
        return list(st.get("exits", [])) if st else []

    def unmet(self, requires: Mapping[str, Any], inventory: Any) -> list[str]:
        inv = self._effective(Inventory.coerce(inventory))
        return unmet_requirements(requires, inv.card_level, inv.items, inv.events)

    def path(self, src: str, dst: str, inventory: Any = None, *, ignore_requires: bool = False) -> list[str] | None:
        """Shortest stage path src -> dst honouring exit requirements for `inventory` (or ignoring them)."""
        if src not in self.stages or dst not in self.stages:
            return None
        inv = self._effective(Inventory.coerce(inventory))
        prev: dict[str, str | None] = {src: None}
        dq = deque([src])
        while dq:
            cur = dq.popleft()
            if cur == dst:
                out = []
                while cur is not None:
                    out.append(cur)
                    cur = prev[cur]
                return out[::-1]
            for ex in self.exits_from(cur):
                to = ex["to"]
                if to in prev or self.stages[to].get("kind") == "overlay_red":
                    continue
                if not ignore_requires and unmet_requirements(
                    ex.get("requires", {}), inv.card_level, inv.items, inv.events
                ):
                    continue
                prev[to] = cur
                dq.append(to)
        return None

    # -- inference from what memory can show (card level, items)
    def _effective(self, inv: Inventory) -> Inventory:
        """Add events implied by the card level and by reward items the player holds."""
        ev = set(inv.events)
        for cs in self.card_sources:
            if cs["level"] <= inv.card_level:
                ev.add(cs["event"])
        for iid, it in self.items.items():
            if iid in inv.items:
                for loc in it.get("locations", []):
                    if loc.get("kind") == "reward" and (loc.get("requires") or {}).get("event"):
                        ev.add(loc["requires"]["event"])
        return Inventory(inv.card_level, inv.items, frozenset(ev))

    # -- helpers requested by the brain
    def doors_requiring(self, level: int, *, include_alternatives: bool = False) -> list[Door]:
        """Doors whose best-estimate card level is `level` (optionally also those where another source says so)."""
        if not _is_level(level):
            raise ValueError(f"card level must be 1..7, not {level!r}")
        return [
            d
            for d in self.doors.values()
            if d.card_level == level or (include_alternatives and level in d.card_level_alternatives)
        ]

    def items_in(self, stage_id: str) -> list[ItemPlacement]:
        """Item placements whose stage list contains this stage (or its root stage / variants of it)."""
        root = self.canonical(stage_id)
        out: list[ItemPlacement] = []
        for iid, it in self.items.items():
            for loc in it.get("locations", []):
                if root not in {self.canonical(s) for s in loc.get("stage_ids", [])}:
                    continue
                did = loc.get("door_id")
                door = self.doors.get(did) if did else None
                out.append(
                    ItemPlacement(
                        iid,
                        it["name"],
                        tuple(loc["stage_ids"]),
                        loc.get("where", ""),
                        loc["kind"],
                        did,
                        door.card_level if door else None,
                        loc.get("quantity"),
                        (loc.get("requires") or {}).get("event"),
                        loc["evidence"],
                    )
                )
        return out

    def hazards_in(self, stage_id: str) -> list[dict]:
        root = self.canonical(stage_id)
        return [h for h in self.hazards.values() if root in {self.canonical(s) for s in h.get("stage_ids", [])}]

    def card_source(self, level: int) -> dict:
        for cs in self.card_sources:
            if cs["level"] == level:
                return cs
        raise KeyError(level)

    def ammo_caps_after(self, events: Iterable[str]) -> dict[str, int]:
        """Maximum carry caps once the given events are done (later rows override earlier ones)."""
        if isinstance(events, (str, bytes)):
            raise TypeError("events must be a collection of event ids, not a string")
        done, caps = set(events or ()), {}
        for row in self.combat.get("ammo_caps", []):
            ev = row.get("after_event")
            if ev is None or ev in done:
                caps.update(row.get("caps", {}))
        return caps

    def route_stage_sequence(self) -> list[str]:
        """The whole story route as one stage-id sequence (legs joined without repeating the join stage)."""
        seq: list[str] = []
        for lg in self.legs:
            seq.extend(lg.stage_path[1:] if seq and seq[-1] == lg.stage_path[0] else lg.stage_path)
        return seq

    def route_after(self, stage_id: str, *, after_leg: str | None = None) -> list[Leg]:
        """Legs that come after the first leg containing stage_id (variants resolve to their root stage).

        `after_leg` pins the position when the stage occurs in several legs (the armory, canyon and
        underground passage are visited more than once). Unknown stage -> empty list.
        """
        if after_leg is not None:
            for i, lg in enumerate(self.legs):
                if lg.id == after_leg:
                    return list(self.legs[i + 1 :])
            raise KeyError(after_leg)
        root = self.canonical(stage_id)
        for i, lg in enumerate(self.legs):
            if root in {self.canonical(s) for s in lg.stage_path}:
                return list(self.legs[i + 1 :])
        return []

    # -- the decision helper
    def _leg_done(self, leg: Leg, inv: Inventory) -> bool:
        if leg.done_when_item and leg.done_when_item in inv.items:
            return True
        return bool(leg.completes) and all(e in inv.events for e in leg.completes)

    def _unblockers(self, blocked: Iterable[str]) -> tuple[str, ...]:
        """Leg ids that supply what an unmet requirement lacks (card level, item or event)."""
        out: list[str] = []
        for b in blocked:
            kind, _, val = b.partition(":") if ":" in b else ("card", "", b.split(">=")[-1])
            for lg in self.legs:
                hit = False
                if kind == "event":
                    hit = val in lg.completes
                elif kind == "item":
                    hit = any(i == val for i, _ in lg.pickups)
                elif kind == "any_item":
                    hit = any(i in val.split("|") for i, _ in lg.pickups)
                elif kind == "card":
                    src = next((c for c in self.card_sources if c["level"] == int(val)), None)
                    hit = bool(src) and src["event"] in lg.completes
                if hit and lg.id not in out:
                    out.append(lg.id)
                    break
        return tuple(out)

    def next_objective(self, stage_id: str, inventory: Any = None) -> Objective | None:
        """What to do next at `stage_id` given the inventory (None when the route is finished).

        Progress is inferred from what memory can show: card level, held items, the stage id itself (variant
        ids such as "after the call" imply events) and any events the caller passes. A level N card implies
        the card sources 1..N were done; reward items imply their event. The first not-yet-done leg whose path
        contains the stage is the active one. This is a heuristic: the result carries the leg id so callers
        can log it, and off_route=True when the stage is not on the active leg (next_stage then heads back).
        """
        inv0 = Inventory.coerce(inventory)
        if not isinstance(stage_id, str) or stage_id not in self.stages:
            # position unknown (stale/empty memory read): do not tell the caller to restart the story
            return Objective(
                "", "position unknown: read the stage id again before acting", stage_id, stage_id, None, "", (), (),
                False, True, (), (), (), "UNVERIFIED", True,
            )  # fmt: skip
        inv = self._effective(
            Inventory(inv0.card_level, inv0.items, inv0.events | frozenset(self.stage_implied.get(stage_id, ())))
        )
        root = self.canonical(stage_id)
        last_done = max((i for i, lg in enumerate(self.legs) if self._leg_done(lg, inv)), default=-1)
        candidates = self.legs[last_done + 1 :]
        if not candidates:
            return None
        chosen: Leg | None = None
        for lg in candidates:
            roots = [self.canonical(s) for s in lg.stage_path]
            if root not in roots:
                continue
            if not lg.completes and not lg.done_when_item and len(roots) > 1 and root == roots[-1]:
                continue  # a pure transit leg: arriving at its end means it is finished
            chosen = lg
            break
        if chosen is None and root == self.canonical(self.legs[-1].stage_path[-1]):
            return None  # standing on the last stage of the route
        off_route = chosen is None
        if chosen is None:
            chosen = candidates[0]
        roots = [self.canonical(s) for s in chosen.stage_path]
        target: str | None = None
        if off_route:
            target = chosen.stage_path[0]
        else:
            i = roots.index(root)
            target = chosen.stage_path[i + 1] if i + 1 < len(chosen.stage_path) else None
        next_stage: str | None = None
        via, blocked = "", ()
        if target is not None and target != stage_id:
            here = stage_id if stage_id in self.stages else root
            direct = [e for e in self.exits_from(here) if e["to"] == target]
            if direct:
                best = min(
                    direct,
                    key=lambda e: len(unmet_requirements(e.get("requires", {}), inv.card_level, inv.items, inv.events)),
                )
                next_stage, via = target, best.get("via", "")
                blocked = tuple(unmet_requirements(best.get("requires", {}), inv.card_level, inv.items, inv.events))
            else:
                hop = self.path(here, target, inv) or self.path(here, target, ignore_requires=True)
                if hop and len(hop) > 1:
                    next_stage = hop[1]
                    ex = next(e for e in self.exits_from(here) if e["to"] == next_stage)
                    via = ex.get("via", "")
                    blocked = tuple(unmet_requirements(ex.get("requires", {}), inv.card_level, inv.items, inv.events))
        here_items = tuple(i for i, s in chosen.pickups if self.canonical(s) == root and i not in inv.items)
        return Objective(
            chosen.id,
            chosen.objective,
            stage_id,
            root,
            next_stage,
            via,
            blocked,
            self._unblockers(blocked),
            chosen.backtrack,
            off_route,
            tuple(h["id"] for h in self.hazards_in(stage_id)),
            chosen.codec_ids,
            here_items,
            chosen.evidence,
        )


# --------------------------------------------------------------------------------------------- loading


def load_pack(path: str | Path | None = None) -> dict[str, dict]:
    """Read the five JSON files into a dict {stages, doors, items, route, combat}."""
    base = Path(path) if path is not None else PACK_DIR
    return {key: json.loads((base / name).read_text(encoding="utf-8")) for key, name in FILES.items()}


@lru_cache(maxsize=1)
def _default() -> Knowledge:
    return Knowledge.from_pack(load_pack())


def load_knowledge(path: str | Path | None = None, *, validate: bool = True) -> Knowledge:
    """Load (and by default validate) the pack. The default path is cached; pass a path to load another copy."""
    if path is None and validate:
        return _default()
    return Knowledge.from_pack(load_pack(path), validate=validate)


def next_objective(stage_id: str, inventory: Any = None) -> Objective | None:
    return load_knowledge().next_objective(stage_id, inventory)


def doors_requiring(level: int, *, include_alternatives: bool = False) -> list[Door]:
    return load_knowledge().doors_requiring(level, include_alternatives=include_alternatives)


def items_in(stage_id: str) -> list[ItemPlacement]:
    return load_knowledge().items_in(stage_id)


def route_after(stage_id: str, *, after_leg: str | None = None) -> list[Leg]:
    return load_knowledge().route_after(stage_id, after_leg=after_leg)
