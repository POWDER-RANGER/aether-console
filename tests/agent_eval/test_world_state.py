"""SYNTHETIC tests for world_state: the frozen dataclasses and the geometry helpers. Pure arithmetic on hand-made values;
no game, no process, no memory. They pin the yaw/bearing conventions the skills code against (yaw 0 = +z, 1024 = +x,
4096 per turn; bearing 0 = +z, 90 = +x) and say nothing about the live game."""

import dataclasses
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import world_state as ws  # noqa: E402


def test_dist2d_two_and_three_tuples():
    assert ws.dist2d((0, 0), (3, 4)) == 5.0
    assert ws.dist2d((0, 999, 0), (3, -999, 4)) == 5.0  # (x, y, z): y ignored
    assert ws.dist2d((0, 0, 0), (3, 4)) == 5.0  # mixed forms


@pytest.mark.parametrize("a,b", [(None, (1, 1)), ((1, 1), None), ((None, 1), (1, 1)), ((1,), (1, 1))])
def test_dist2d_missing_is_none(a, b):
    assert ws.dist2d(a, b) is None
    assert ws.bearing_deg(a, b) is None


def test_bearing_axes_follow_the_documented_convention():
    o = (0, 0)
    assert ws.bearing_deg(o, (0, 100)) == 0.0  # +z
    assert ws.bearing_deg(o, (100, 0)) == 90.0  # +x
    assert ws.bearing_deg(o, (0, -100)) == 180.0  # -z (UP)
    assert ws.bearing_deg(o, (-100, 0)) == 270.0  # -x (LEFT)
    assert ws.bearing_deg(o, o) is None  # no direction to the same point


def test_angle_diff_wraps_and_is_signed():
    assert ws.angle_diff_deg(10, 350) == 20
    assert ws.angle_diff_deg(350, 10) == -20
    assert ws.angle_diff_deg(0, 180) == 180  # the half turn is +180, never -180
    assert ws.angle_diff_deg(180, 0) == 180
    assert ws.angle_diff_deg(None, 3) is None


def test_yaw_units():
    assert ws.yaw_to_deg(0) == 0.0
    assert ws.yaw_to_deg(1024) == 90.0
    assert ws.yaw_to_deg(2048) == 180.0
    assert ws.yaw_to_deg(-1024) == 270.0  # int16 negatives wrap
    assert ws.yaw_to_deg(4096 + 1024) == 90.0
    assert ws.deg_to_yaw(90) == 1024
    assert ws.deg_to_yaw(360) == 0
    assert ws.yaw_to_deg(None) is None and ws.deg_to_yaw(None) is None


def test_facing_error_sign_and_zero():
    # facing +z (yaw 0): a target on +x is 90 deg clockwise, on -x is 90 deg counter-clockwise, behind is 180
    assert ws.facing_error_deg(0, 90.0) == 90.0
    assert ws.facing_error_deg(0, 270.0) == -90.0
    assert ws.facing_error_deg(0, 180.0) == 180.0
    # facing +x (yaw 1024): a target on +x is dead ahead
    assert ws.facing_error_deg(1024, 90.0) == 0.0
    assert ws.facing_error_deg(1024, 0.0) == -90.0  # +z is counter-clockwise of +x
    assert ws.facing_error_deg(None, 10.0) is None and ws.facing_error_deg(0, None) is None


def test_facing_error_matches_a_geometric_target():
    player, target = (0, 0, 0), (1000, 0, 1000)  # up-right diagonal, 45 deg clockwise of +z
    b = ws.bearing_deg(player, target)
    assert math.isclose(b, 45.0)
    assert math.isclose(ws.facing_error_deg(0, b), 45.0)
    assert math.isclose(ws.facing_error_deg(512, b), 0.0)  # yaw 512 = 45 deg


def test_enemy_facing_error_cone_check():
    # a guard at the origin facing +x (yaw 1024); the player is straight ahead, then behind
    g = ws.Enemy(id=1, x=0, y=0, z=0, yaw=1024)
    assert ws.enemy_facing_error_deg(g, (1000, 0, 0)) == 0.0
    assert abs(ws.enemy_facing_error_deg(g, (-1000, 0, 0))) == 180.0
    assert ws.enemy_facing_error_deg(ws.Enemy(id=2), (0, 0, 0)) is None  # unknown pose
    assert ws.enemy_facing_error_deg(g, (0, 0, 0)) is None  # same spot, no bearing


def test_status_flags_names_known_bits_only():
    assert ws.status_flags(0x811) == ("first_person", "moving", "attacking")
    assert ws.status_flags(0x2080A004) == ()  # the death word sets none of the named status bits
    assert ws.status_flags(None) == ()


def test_dataclasses_are_frozen_with_defaults():
    e = ws.Enemy(id=7, x=1, y=2, z=3)
    with pytest.raises(dataclasses.FrozenInstanceError):
        e.x = 5
    assert e.kind == "guard" and e.dist is None and e.pos == (1, 2, 3)
    w = ws.WorldState()
    assert w.enemies == () and w.inventory is None and not w.readable
    names = [f.name for f in dataclasses.fields(ws.WorldState)][:12]
    assert names == [
        "t", "stage", "player_xyz", "player_yaw", "life", "max_life", "alert", "o2", "inventory", "enemies", "doors", "items",
    ]  # fmt: skip
    inv_names = [f.name for f in dataclasses.fields(ws.Inventory)][:9]
    assert inv_names == [
        "weapon",
        "ammo",
        "magazine",
        "mag_capacity",
        "item",
        "items",
        "card_level",
        "stance",
        "status",
    ]
    en = [f.name for f in dataclasses.fields(ws.Enemy)][:11]
    assert en == ["id", "x", "y", "z", "yaw", "alert", "life", "dist", "bearing", "kind", "source"]


def test_inventory_helpers():
    inv = ws.Inventory(weapon="SOCOM", ammo=38, magazine=12, items={"Ration": 2}, ammo_all={"SOCOM": 38}, stance=1)
    assert inv.spare == 26 and inv.stance_name == "crouch"
    assert inv.owns("Ration") and inv.owns("SOCOM") and not inv.owns("Rope")
    assert inv.count("Ration") == 2 and inv.count("Rope") == 0
    assert ws.Inventory(ammo=5).spare is None  # magazine unknown


def test_world_state_queries():
    far = ws.Enemy(id=1, x=0, y=0, z=0, dist=900.0)
    near = ws.Enemy(id=2, x=0, y=0, z=0, dist=200.0)
    unk = ws.Enemy(id=3)
    cam = ws.Enemy(id=4, dist=50.0, kind="camera")
    w = ws.WorldState(
        stage="s00a", player_xyz=(10, 20, 30), enemies=ws.sort_by_dist([far, unk, near, cam]), alert=2, player_yaw=0
    )
    assert [e.id for e in w.enemies] == [4, 2, 1, 3]  # unknown distance last
    assert w.readable and w.player_xz == (10, 30) and w.alert_name == "evasion"
    assert w.nearest_enemy().id == 2  # the camera kind is not a guard
    assert w.nearest_enemy(max_dist=100) is None
    assert w.nearest_enemy(kinds=("camera",)).id == 4
    assert w.enemy_by_id(1) is far and w.enemy_by_id(99) is None
    assert [e.id for e in w.guards()] == [2, 1, 3]
    e = ws.Enemy(id=9, bearing=90.0)
    assert w.facing_error(e) == 90.0
