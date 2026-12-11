"""Tests for the mgs1 knowledge pack and its loader (agent-eval/live/knowledge.py).

Part 1 validates the SHIPPED data (no synthetic input). Part 2 is SYNTHETIC: it corrupts deep copies of the
shipped pack in memory to prove the validator rejects unknown ids, bad evidence labels, banned words, bad card
levels, cycles, disconnected stages and impossible routes. Nothing here touches the game or any file.
"""

import copy
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import knowledge as kn  # noqa: E402

PACK_DIR = ROOT / "game-packs" / "mgs1" / "knowledge"

# Words that must never appear in the repo. Built from fragments so this file holds none of them whole.
_FRAGMENTS = [
    ("mer", "yl"),
    ("ota", "con"),
    ("oce", "lot"),
    ("man", "tis"),
    ("sna", "ke"),
    ("vulcan ", "raven"),
    ("sniper ", "wolf"),
    ("metal ", "gear"),
    ("so", "com"),
    ("fa", "mas"),
    ("psg", "1"),
    ("sting", "er"),
    ("nik", "ita"),
    ("kon", "ami"),
    ("dar", "pa"),
    ("emme", "rich"),
    ("mei ", "ling"),
    ("silver", "burgh"),
    ("gr", "ay fox"),
    ("gr", "ey fox"),
    ("hind ", "d"),
    ("campb", "ell"),
    ("nao", "mi hunter"),
    ("fox", "hound"),
    ("outer ", "heaven"),
    ("shadow ", "moses"),
    ("twin ", "snakes"),
    ("decoy ", "octopus"),
    ("cyborg ", "ninja"),
    ("sol", "id sna"),
    ("liqu", "id sna"),
    ("rev", "olver oce"),
]  # NOT exhaustive: it only catches the fragments listed here

BANNED = ["".join(f) for f in _FRAGMENTS]

LIVE_VERIFIED_STAGES = {"s00a", "s01a", "s02c", "s04a", "s04c"}
# The three laptop trips look identical from stage, card and items, so the start-of-leg check skips them.
AMBIGUOUS_LEGS = {"leg_pal_cold", "leg_pal_cold_return", "leg_pal_hot"}


@pytest.fixture(scope="module")
def pack():
    return kn.load_pack()


@pytest.fixture(scope="module")
def know():
    return kn.load_knowledge()


@pytest.fixture()
def bad(pack):
    """A fresh deep copy of the shipped pack to corrupt (SYNTHETIC)."""
    return copy.deepcopy(pack)


def _problems(p, **kw):
    return kn.validate_pack(p, **kw)


def _has(problems, needle):
    return any(needle in x for x in problems)


# ------------------------------------------------------------------------------ shipped data


def test_shipped_pack_is_valid(pack):
    assert _problems(pack, banned=BANNED) == []


def test_all_five_files_exist_and_parse():
    for name in kn.FILES.values():
        assert json.loads((PACK_DIR / name).read_text(encoding="utf-8"))


def test_no_banned_words_anywhere_in_the_pack_dir_loader_and_this_test():
    files = [*PACK_DIR.glob("*"), ROOT / "agent-eval" / "live" / "knowledge.py", Path(__file__)]
    rx = [re.compile(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", re.I) for w in BANNED]
    for f in files:
        text = f.read_text(encoding="utf-8")
        for r in rx:
            assert not r.search(text), f"{f.name} contains a banned word"


def test_evidence_labels_are_allowed_and_verified_is_limited_to_live_facts(pack, know):
    assert all(kn.ALLOWED_EVIDENCE >= {st["evidence"]} for st in know.stages.values())
    verified_stages = {sid for sid, st in know.stages.items() if st["evidence"] == "VERIFIED"}
    assert verified_stages == LIVE_VERIFIED_STAGES
    # route, doors and combat: nothing is claimed live-verified
    for key in ("route", "doors", "combat"):
        assert '"evidence": "VERIFIED"' not in json.dumps(pack[key])
    # door and leg records are all UNVERIFIED (read from walkthroughs)
    assert {d.evidence for d in know.doors.values()} == {"UNVERIFIED"}


def test_every_card_level_has_one_source_and_doors_use_levels_1_to_7(know):
    assert sorted(cs["level"] for cs in know.card_sources) == [1, 2, 3, 4, 5, 6, 7]
    for d in know.doors.values():
        assert d.card_level is None or d.card_level in range(1, 8)
        assert all(a in range(1, 8) for a in d.card_level_alternatives)


def test_stage_graph_has_72_stages_and_everything_reachable_from_start(know):
    assert len(know.stages) == 72 and know.start_stage == "s00a"
    for sid, st in know.stages.items():
        if st["kind"] != "overlay_red":
            assert know.path(know.start_stage, sid, ignore_requires=True) is not None, sid


def test_route_visits_the_five_live_stages_and_ends_at_the_ending(know):
    seq = know.route_stage_sequence()
    assert seq[0] == "s00a" and seq[-1] == "s20a"
    assert LIVE_VERIFIED_STAGES - {"s02c"} <= set(seq)
    # the live hangar id s02c is a variant of a stage on the route (the route walks the hangar as s02a / s02d)
    assert know.canonical("s02c") in {know.canonical(s) for s in seq}
    assert "s03b" in seq and "s16d" in seq


def test_every_event_is_completed_by_exactly_one_leg(know):
    done = [e for lg in know.legs for e in lg.completes]
    assert sorted(done) == sorted(know.events)


def test_item_locations_resolve_to_known_doors_and_stages(know):
    for it in know.items.values():
        for loc in it["locations"]:
            assert all(s in know.stages for s in loc["stage_ids"])
            assert loc.get("door_id") is None or loc["door_id"] in know.doors


def test_pack_has_no_commercial_weapon_ids_but_keeps_memory_slots(know):
    assert know.items["w_pistol"]["memory"] == {"kind": "weapon", "index": 0}
    assert know.items["w_sniper_rifle"]["memory"] == {"kind": "weapon", "index": 9}
    assert know.items["i_id_card"]["memory"] == {"kind": "item", "index": 17}


# ------------------------------------------------------------------------------ helpers on shipped data


def test_doors_requiring(know):
    lv5 = {d.id for d in kn.doors_requiring(5)}
    assert {"AR-5", "NB1-8", "NB1-9", "NB1-6"} <= lv5
    assert all(d.card_level == 5 for d in kn.doors_requiring(5))
    assert "TH-3" in {d.id for d in know.doors_requiring(4, include_alternatives=True)}
    with pytest.raises(ValueError):
        kn.doors_requiring(8)
    for lv in range(1, 8):
        assert kn.doors_requiring(lv), lv


def test_items_in_resolves_variants_and_reports_door_levels():
    placed = {(p.item_id, p.card_level) for p in kn.items_in("s04a")}
    assert ("w_sniper_rifle", 5) in placed and ("w_rifle", 2) in placed and ("w_c4", 1) in placed
    # a variant stage resolves to its root: s02d is a hangar variant, the mine detector is placed at the hangar
    assert "i_mine_detector" in {p.item_id for p in kn.items_in("s02d")}
    assert kn.items_in("s20a") == []


def test_route_after_is_strictly_later_and_pins_repeat_stages(know):
    legs = kn.route_after("s05a")
    assert legs and legs[0].id == "leg_tank"
    first = know.legs[0].id
    assert kn.route_after("s00a")[0].id != first
    pinned = kn.route_after("s04a", after_leg="leg_backtrack_sniper_rifle")
    assert pinned[0].id == "leg_return_to_passage"
    assert kn.route_after("zzzz") == []
    with pytest.raises(KeyError):
        kn.route_after("s04a", after_leg="nope")


def test_next_objective_basic_progression():
    o = kn.next_objective("s00a", {})
    assert o.leg_id == "leg_dock" and o.next_stage == "s01a" and o.blocked_by == ()
    # cutscene overlays resolve to their parent stage
    assert kn.next_objective("d00a", {}).canonical_stage == "s00a"
    # the armory with a level 1 card and no C4 is blocked on C4, and says which leg gives it
    o = kn.next_objective("s04a", {"card_level": 1})
    assert o.leg_id == "leg_armory_boss" and "item:w_c4" in o.blocked_by and o.pickups_here
    assert o.next_stage == "s04b"


def test_next_objective_uses_card_level_items_and_stage_variants():
    # level 2 card at the hangar before the ally call: the call is the blocker and its leg is named
    o = kn.next_objective("s02c", {"card_level": 2})
    assert o.next_stage == "s02d" and o.blocked_by == ("event:ev_ally_contact_call",)
    assert o.unblock_legs == ("leg_armory_loot_call",)
    # the variant id s02d itself implies the call was made; the infrared corridor now needs goggles or cigarettes
    o = kn.next_objective("s02d", {"card_level": 2})
    assert o.leg_id == "leg_hangar_to_canyon" and o.next_stage == "s05a"
    assert o.blocked_by == ("any_item:i_thermal|i_cigs",)
    assert kn.next_objective("s02d", {"card_level": 2, "items": {"i_cigs": 1}}).blocked_by == ()


def test_next_objective_backtrack_and_end_of_route():
    o = kn.next_objective("s10a", {"card_level": 5})
    assert o.leg_id == "leg_backtrack_sniper_rifle" and o.backtrack
    o = kn.next_objective("s10a", {"card_level": 5, "items": ["w_sniper_rifle"]})
    assert o.leg_id == "leg_sniper1" and "codec_save" in o.codec_ids
    assert kn.next_objective("s20a", {"card_level": 7}) is None


def test_next_objective_off_route_points_back_and_unknown_stage_is_safe():
    # with nothing done, the first leg containing the stage is active (on route)
    o = kn.next_objective("s09a", {})
    assert (o.leg_id, o.off_route, o.next_stage) == ("leg_caves_passage", False, "s10a")
    # the start stage with a level 4 card: the start leg is long done, so the stage is off route and points back
    o = kn.next_objective("s00a", {"card_level": 4})
    assert (o.leg_id, o.off_route, o.next_stage, o.unknown_stage) == ("leg_restroom_card", True, "s01a", False)
    for sid in ("not_a_stage", None, ""):
        o = kn.next_objective(sid, {})
        assert o.unknown_stage and o.off_route and o.next_stage is None and o.leg_id == ""
    assert not kn.next_objective("s00a", {}).unknown_stage


def test_next_objective_at_the_start_of_each_leg_names_that_leg(know):
    """Replays the shipped route: at the first stage of every leg, with the inventory the earlier legs give,
    the loader must name that leg (except the laptop trips, which are indistinguishable by design)."""
    items, events, card = {"i_cigs", "i_scope"}, set(), 0
    for lg in know.legs:
        o = know.next_objective(lg.stage_path[0], {"card_level": card, "items": set(items), "events": set(events)})
        if lg.id not in AMBIGUOUS_LEGS:
            assert o is not None and o.leg_id == lg.id, (lg.id, o and o.leg_id)
        items |= {i for i, _ in lg.pickups}
        for e in lg.completes:
            events.add(e)
            card = max([card] + [c["level"] for c in know.card_sources if c["event"] == e])


def test_inventory_coercion():
    assert kn.Inventory.coerce(None) == kn.Inventory()
    inv = kn.Inventory.coerce({"card_level": 3, "items": {"w_c4": 2, "w_stun": 0}, "events": ["ev_x"]})
    assert inv.card_level == 3 and inv.items == frozenset({"w_c4"}) and inv.events == frozenset({"ev_x"})
    with pytest.raises(TypeError):
        kn.Inventory.coerce(5)


def test_ammo_caps_follow_progress(know):
    assert know.ammo_caps_after([])["w_pistol"] == 25
    caps = know.ammo_caps_after(["ev_duelist_defeated"])
    assert caps["w_pistol"] == 49 and caps["w_rifle"] == 101
    assert know.ammo_caps_after(know.events)["w_pistol"] == 217


# ------------------------------------------------------------------------------ SYNTHETIC corrupt data


def _stage(p, sid):
    return next(s for s in p["stages"]["stages"] if s["id"] == sid)


def test_synthetic_unknown_stage_in_exit_is_rejected(bad):
    _stage(bad, "s00a")["exits"][0]["to"] = "s99z"
    assert _has(_problems(bad), "unknown target 's99z'")


def test_synthetic_unknown_item_event_door_boss_hazard_references_are_rejected(bad):
    _stage(bad, "s04a")["exits"][0]["requires"] = {"item": "w_missing"}
    _stage(bad, "s02c")["exits"][0]["requires"] = {"event": "ev_missing"}
    bad["items"]["items"][0]["locations"][0]["door_id"] = "ZZ-9"
    bad["doors"]["card_sources"][1]["boss_id"] = "boss_missing"
    _stage(bad, "s00a")["hazards"] = ["hz_missing"]
    bad["route"]["legs"][0]["door_ids"] = ["ZZ-1"]
    bad["combat"]["ammo_caps"][0]["caps"]["w_missing"] = 1
    p = _problems(bad)
    for needle in (
        "unknown item 'w_missing'",
        "unknown event 'ev_missing'",
        "unknown door 'ZZ-9'",
        "unknown boss 'boss_missing'",
        "unknown hazard 'hz_missing'",
        "unknown door 'ZZ-1'",
        "combat.ammo_caps[0]: unknown item",
    ):
        assert _has(p, needle), needle


def test_synthetic_bad_evidence_labels_are_rejected(bad):
    _stage(bad, "s00a")["evidence"] = "PROBABLY TRUE"
    bad["doors"]["doors"][0]["evidence"] = "verified"  # wrong case
    bad["route"]["legs"][0]["pickups"][0]["evidence"] = "SORT OF"  # nested record
    del bad["items"]["items"][0]["locations"][0]["evidence"]
    p = _problems(bad)
    assert _has(p, "bad evidence label 'PROBABLY TRUE'")
    assert _has(p, "bad evidence label 'verified'")
    assert _has(p, "bad evidence label 'SORT OF'")
    assert _has(p, "record has no evidence label")


def test_synthetic_card_levels_outside_1_to_7_are_rejected(bad):
    bad["doors"]["doors"][0]["card_level"] = 8
    bad["doors"]["doors"][1]["card_level"] = 0
    _stage(bad, "s07a")["exits"][0]["requires"] = {"card_level": 9}
    bad["doors"]["card_sources"][0]["level"] = 11
    p = _problems(bad)
    assert _has(p, "card level 8 is not in 1..7") and _has(p, "card level 0 is not in 1..7")
    assert _has(p, "card level 9 is not in 1..7") and _has(p, "card level 11 is not in 1..7")
    assert _has(p, "no source for card level(s) [1]")


def test_synthetic_card_door_without_level_and_duplicate_source_level_are_rejected(bad):
    door = next(d for d in bad["doors"]["doors"] if d["access"] == "card")
    door["card_level"] = None
    bad["doors"]["card_sources"][1]["level"] = 1
    p = _problems(bad)
    assert _has(p, "access is card but card_level is null") and _has(p, "has two sources")


def test_synthetic_duplicate_ids_are_rejected(bad):
    bad["stages"]["stages"].append(copy.deepcopy(bad["stages"]["stages"][0]))
    bad["doors"]["doors"].append(copy.deepcopy(bad["doors"]["doors"][0]))
    bad["items"]["items"].append(copy.deepcopy(bad["items"]["items"][0]))
    bad["route"]["events"].append(copy.deepcopy(bad["route"]["events"][0]))
    p = _problems(bad)
    for where in ("stages.stages", "doors.doors", "items.items", "route.events"):
        assert _has(p, f"{where}: duplicate id"), where


def test_synthetic_disconnected_stage_is_rejected(bad):
    extra = copy.deepcopy(_stage(bad, "s20a"))
    extra.update(id="s77x", name="orphan", parent=None, exits=[])
    bad["stages"]["stages"].append(extra)
    assert _has(_problems(bad), "s77x is not reachable from the start stage s00a")


def test_synthetic_cut_edge_disconnects_the_tail(bad):
    st = _stage(bad, "s17a")
    st_prev = _stage(bad, "s16d")
    st_prev["exits"] = [e for e in st_prev["exits"] if e["to"] != "s17a"]
    p = _problems(bad)
    assert _has(p, "s17a is not reachable") and _has(p, "s20a is not reachable")
    assert st["id"] == "s17a"


def test_synthetic_overlay_stage_may_be_unreachable_but_unknown_start_is_not_ok(bad):
    assert not _has(_problems(bad), "s03ar is not reachable")  # RED overlays stay out of the story graph
    bad["stages"]["start_stage"] = "s00z"
    assert _has(_problems(bad), "start_stage 's00z'")


def test_synthetic_parent_cycle_is_rejected(bad):
    _stage(bad, "s00a")["parent"] = "d00a"  # d00a's parent is s00a: a two-stage cycle
    assert _has(_problems(bad), "parent chain is a cycle")


def test_synthetic_unknown_parent_is_rejected(bad):
    _stage(bad, "s02c")["parent"] = "s88a"
    assert _has(_problems(bad), "unknown parent 's88a'")


def test_synthetic_route_with_a_non_edge_step_is_rejected(bad):
    leg = bad["route"]["legs"][0]
    leg["stage_path"] = ["s00a", "s17a"]
    assert _has(_problems(bad), "s00a -> s17a is not an exit")


def test_synthetic_route_step_missing_its_requirement_is_rejected(bad):
    # drop the C4 pickup: the armory south room (and everything after it) loses its key requirement
    for leg in bad["route"]["legs"]:
        leg["pickups"] = [p for p in leg["pickups"] if p["item_id"] != "w_c4"]
    p = _problems(bad)
    assert _has(p, "item:w_c4") and _has(p, "which earlier legs do not provide")


def test_synthetic_route_event_ordering_cycle_is_rejected(bad):
    # swap two boss legs so an exit needs an event that only a LATER leg completes
    legs = bad["route"]["legs"]
    names = [lg["id"] for lg in legs]
    i, j = names.index("leg_heli"), names.index("leg_sniper2")
    legs[i]["completes"], legs[j]["completes"] = legs[j]["completes"], legs[i]["completes"]
    assert _problems(bad)


def test_synthetic_route_continuity_duplicate_event_and_missing_event_are_rejected(bad):
    legs = bad["route"]["legs"]
    legs[3]["stage_path"] = ["s04a"]  # leg 3 now starts somewhere the previous leg did not end
    legs[5]["completes"].append(legs[3]["completes"][0])  # same event completed twice
    bad["route"]["events"].append(dict(copy.deepcopy(bad["route"]["events"][0]), id="ev_never_done"))
    p = _problems(bad)
    assert _has(p, "but the previous leg ended at")
    assert _has(p, "already completed by")
    assert _has(p, "event ev_never_done is not completed by any leg")


def test_synthetic_pickup_must_match_items_json_and_leg_path(bad):
    leg = bad["route"]["legs"][0]
    leg["pickups"].append({"item_id": "w_sniper_rifle", "stage_id": "s00a"})  # not placed at the dock
    leg["pickups"].append({"item_id": "w_stun", "stage_id": "s20a"})  # not on this leg's path
    leg["pickups"].append({"item_id": "i_unknown", "stage_id": "s00a"})
    p = _problems(bad)
    assert _has(p, "items.json has no location of w_sniper_rifle at s00a")
    assert _has(p, "which is not on the leg path")
    assert _has(p, "pickup of unknown item 'i_unknown'")


def test_synthetic_item_location_door_must_share_a_stage(bad):
    loc = next(loc for it in bad["items"]["items"] for loc in it["locations"] if loc.get("door_id") == "AR-5")
    loc["stage_ids"] = ["s20a"]
    assert _has(_problems(bad), "do not overlap door AR-5")


def test_synthetic_memory_slot_collision_and_range_are_rejected(bad):
    bad["items"]["items"][1]["memory"] = dict(bad["items"]["items"][0]["memory"])
    bad["items"]["items"][2]["memory"] = {"kind": "weapon", "index": 12}
    p = _problems(bad)
    assert _has(p, "used twice") and _has(p, "bad memory slot")


def test_synthetic_banned_word_is_rejected_case_insensitively_and_by_whole_word(bad):
    word = BANNED[0]
    _stage(bad, "s00a")["name"] = f"Loading dock of {word.upper()}"
    p = _problems(bad, banned=BANNED)
    assert _has(p, "banned word")
    # a longer word that merely contains the banned text is not flagged
    bad2 = copy.deepcopy(bad)
    _stage(bad2, "s00a")["name"] = f"Loading dock {word}xyz"
    assert not _has(_problems(bad2, banned=BANNED), "banned word")


def test_synthetic_wrong_schema_profile_and_missing_file_are_rejected(bad):
    bad["stages"]["_schema"] = "aether.knowledge.stages.v0"
    bad["items"]["profile"] = "other"
    del bad["combat"]
    p = _problems(bad)
    assert _has(p, "stages: _schema") and _has(p, "combat: file missing")
    bad2 = kn.load_pack()
    bad2["items"]["profile"] = "other"
    assert _has(_problems(bad2), "profile must be 'mgs1'")


def test_synthetic_from_pack_raises_with_all_problems_and_can_skip_validation(bad):
    _stage(bad, "s00a")["exits"][0]["to"] = "s99z"
    bad["doors"]["doors"][0]["card_level"] = 8
    with pytest.raises(kn.KnowledgeError) as ei:
        kn.Knowledge.from_pack(bad)
    assert len(ei.value.problems) >= 2 and "s99z" in str(ei.value)


def test_synthetic_stage_implied_events_must_reference_known_ids(bad):
    bad["route"]["stage_implied_events"][0]["event_ids"] = ["ev_missing"]
    bad["route"]["stage_implied_events"][1]["stage_id"] = "s99z"
    p = _problems(bad)
    assert _has(p, "unknown event 'ev_missing'") and _has(p, "unknown stage 's99z'")


# ------------------------------------------------------------------------------ SYNTHETIC robustness


def test_synthetic_ammo_row_without_after_event_is_a_problem_and_never_a_keyerror(bad, know):
    del bad["combat"]["ammo_caps"][0]["after_event"]
    assert _has(_problems(bad), "missing after_event")
    # the loader helper tolerates the same row (treated as a base row) and a None events argument
    k = kn.Knowledge.from_pack(bad, validate=False)
    assert k.ammo_caps_after(["ev_duelist_defeated"])["w_pistol"] == 49
    assert k.ammo_caps_after(None)["w_pistol"] == know.ammo_caps_after(None)["w_pistol"] == 25


@pytest.mark.parametrize(
    "mutate,needle",
    [
        (lambda p: p["stages"]["stages"][0].__setitem__("exits", ["s01a"]), "expected dict"),
        (lambda p: p["stages"]["stages"][0].__setitem__("exits", None), None),
        (lambda p: p["route"].__setitem__("stage_implied_events", None), None),
        (lambda p: p["route"].__setitem__("stage_implied_events", ["x"]), "expected dict"),
        (lambda p: p["route"]["legs"][0].__setitem__("stage_path", "s00a"), "expected a list"),
        (lambda p: p["items"].__setitem__("items", {"a": 1}), "expected a list"),
        (lambda p: p["doors"]["doors"][0].__setitem__("stage_ids", "s00a"), "expected a list"),
        (lambda p: p["combat"].__setitem__("ammo_caps", ["x"]), "expected dict"),
        (lambda p: p["stages"].__setitem__("hazards", 5), "expected a list"),
    ],
)
def test_synthetic_wrong_container_types_are_reported_not_raised(bad, mutate, needle):
    mutate(bad)
    problems = kn.validate_pack(bad)  # must not raise
    if needle:
        assert _has(problems, needle)
    with pytest.raises(kn.KnowledgeError):
        kn.Knowledge.from_pack(bad)


def test_synthetic_malformed_structure_fallback_is_a_problem_not_a_traceback(bad):
    bad["route"]["legs"][0]["pickups"] = [5]  # not caught by shape checks; the body may raise
    assert kn.validate_pack(bad)


def test_synthetic_bool_card_levels_are_rejected(bad):
    bad["doors"]["card_sources"][0]["level"] = True
    assert _has(_problems(bad), "not in 1..7")


def test_inventory_coercion_is_strict():
    for badinv in (
        {"items": "w_c4"},
        {"events": "ev_x"},
        {"items": {"w_c4": "x"}},
        {"items": {"w_c4": True}},
        {"card_level": True},
        {"card_level": 3.0},
        {"items": [1, 2]},
    ):
        with pytest.raises(TypeError):
            kn.Inventory.coerce(badinv)


def test_doors_requiring_rejects_bool_and_float_levels(know):
    for lv in (True, 3.0, 0, 8):
        with pytest.raises(ValueError):
            know.doors_requiring(lv)


def test_loaded_knowledge_maps_are_read_only(know):
    for m in (know.stages, know.items, know.hazards, know.doors, know.combat):
        with pytest.raises(TypeError):
            m["zzz"] = 1
    assert "zzz" not in kn.load_knowledge().stages


# ------------------------------------------------------------------------------ SYNTHETIC required-field coverage


def _drop(p, path):
    obj = p
    for k in path[:-1]:
        obj = obj[k]
    del obj[path[-1]]


@pytest.mark.parametrize(
    "path,needle",
    [
        (("doors", "doors", 0, "area"), "area"),
        (("doors", "doors", 0, "description"), "description"),
        (("doors", "doors", 0, "card_level"), "card_level"),
        (("items", "items", 0, "name"), "name"),
        (("items", "items", 0, "locations", 0, "stage_ids"), "stage_ids"),
        (("route", "legs", 0, "objective"), "objective"),
    ],
)
def test_synthetic_missing_required_field_is_a_problem_and_never_a_keyerror(bad, path, needle):
    _drop(bad, path)
    assert _has(_problems(bad), needle)
    with pytest.raises(kn.KnowledgeError):
        kn.Knowledge.from_pack(bad)


def test_synthetic_missing_stage_implied_event_ids_is_a_problem(bad):
    if not bad["route"].get("stage_implied_events"):
        pytest.skip("pack has no stage_implied_events")
    del bad["route"]["stage_implied_events"][0]["event_ids"]
    assert _has(_problems(bad), "event_ids")


def test_synthetic_wrong_value_types_are_rejected(bad):
    door = next(d for d in bad["doors"]["doors"] if d.get("behind"))
    door["behind"][0]["quantity"] = "x"
    assert _has(_problems(bad), "behind quantity")


def test_synthetic_non_int_ammo_cap_is_rejected(bad):
    row = bad["combat"]["ammo_caps"][0]
    row["caps"][next(iter(row["caps"]))] = "lots"
    assert _has(_problems(bad), "not an int")


def test_synthetic_from_pack_without_validation_raises_knowledge_error_not_keyerror(bad):
    del bad["doors"]["doors"][0]["area"]
    with pytest.raises(kn.KnowledgeError):
        kn.Knowledge.from_pack(bad, validate=False)


# ------------------------------------------------------------------------------ minor-finding regressions


def test_two_event_leg_is_done_only_when_all_its_events_are_held(know):
    """SYNTHETIC inventory: leg_torture completes both ev_captured and ev_torture_escape."""
    lg = next(x for x in know.legs if x.id == "leg_torture")
    assert len(lg.completes) == 2
    assert not know._leg_done(lg, kn.Inventory(events=frozenset({lg.completes[0]})))
    assert know._leg_done(lg, kn.Inventory(events=frozenset(lg.completes)))
    o = know.next_objective("s04a", {"card_level": 3, "events": ["ev_captured"]})
    assert o.leg_id != "leg_cell_escape"


def test_ammo_caps_after_rejects_a_bare_string(know):
    with pytest.raises(TypeError):
        know.ammo_caps_after("ev_duelist_defeated")
    with pytest.raises(TypeError):
        know.ammo_caps_after(b"ev_duelist_defeated")


def test_inventory_accepts_integral_levels_and_rejects_negative():
    class FakeInt(int):  # stands in for numpy integers (registered Integral subclass behaviour)
        pass

    inv = kn.Inventory.coerce({"card_level": FakeInt(3)})
    assert inv.card_level == 3 and type(inv.card_level) is int
    with pytest.raises(ValueError):
        kn.Inventory.coerce({"card_level": -3})
