"""Offline dry run of the story route. The shipped pack must pass; broken copies (SYNTHETIC) must be caught."""

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-eval" / "live"))

import dry_run  # noqa: E402
from knowledge import load_pack  # noqa: E402

PACK = load_pack(ROOT / "game-packs" / "mgs1" / "knowledge")


def test_shipped_route_passes_end_to_end_with_no_warnings():
    res = dry_run.run()
    assert res.ok, [r.blocking for r in res.blocked]
    assert not any(r.warnings for r in res.legs)
    assert res.final_card_level == 7
    assert "s00a" in res.areas_modelled


def test_boss_without_its_required_item_blocks_the_leg():
    pack = copy.deepcopy(PACK)
    for leg in pack["route"]["legs"]:
        leg["pickups"] = [p for p in leg["pickups"] if p["item_id"] != "w_aa_missile"]
    res = dry_run.run(pack)
    blocked = {r.leg_id for r in res.blocked}
    assert "leg_heli" in blocked


def test_pickup_behind_a_door_above_the_card_held_is_blocking():
    pack = copy.deepcopy(PACK)
    leg = next(lg for lg in pack["route"]["legs"] if lg["id"] == "leg_warhead_descent")
    leg["pickups"].append({"item_id": "i_armor", "stage_id": "s08a"})  # level 6 room on a level 3 pass
    res = dry_run.run(pack)
    rep = next(r for r in res.legs if r.leg_id == "leg_warhead_descent")
    assert any("i_armor" in b and "card_level>=6" in b for b in rep.blocking)


def test_missing_recommended_item_is_a_warning_not_a_block():
    pack = copy.deepcopy(PACK)
    for leg in pack["route"]["legs"]:
        leg["pickups"] = [p for p in leg["pickups"] if p["item_id"] != "i_thermal"]
    res = dry_run.run(pack)
    assert res.ok
    assert any("i_thermal" in w for r in res.legs for w in r.warnings)


def test_cli_exit_code_reflects_blocked_legs(capsys):
    assert dry_run.main([]) == 0
    assert "0 blocked legs" in capsys.readouterr().out
