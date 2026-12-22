import pytest

from aether.perception.combat import CombatObservation
from aether.perception.combat_policies import CombatAimPolicy, InventoryPolicy, InventoryState
from aether.perception.world_state import Fact


def observation(seq, *, t=None, **facts):
    now = seq / 10 if t is None else t
    values = {
        key: value if isinstance(value, Fact) else Fact(value, 0.95, now, "fixture:combat", frame_seq=seq)
        for key, value in facts.items()
    }
    return CombatObservation(seq, now, values), now


def inventory_step(policy, state, seq, *, t=None, **facts):
    obs, now = observation(seq, t=t, item_tray_open=False, **facts)
    return policy.step(state, obs, now, target="SOCOM")


def test_inventory_closes_only_after_target_and_needs_two_fresh_hud_frames():
    policy = InventoryPolicy()
    state, op = inventory_step(policy, InventoryState(), 1, weapon_tray_open=False, equipped_weapon="FAMAS")
    assert op.phase == "OPEN_TRAY"
    assert op.buttons == {"RIGHT_SHOULDER"}
    state, op = inventory_step(policy, state, 2, weapon_tray_open=True, highlighted_weapon="FAMAS")
    assert op.buttons == {"RIGHT_SHOULDER", "DPAD_DOWN"}
    state, op = inventory_step(policy, state, 2, weapon_tray_open=True, highlighted_weapon="FAMAS")
    assert not op.buttons
    state, op = inventory_step(policy, state, 3, weapon_tray_open=True, highlighted_weapon="FAMAS")
    assert op.buttons == {"RIGHT_SHOULDER"}
    state, op = inventory_step(policy, state, 4, weapon_tray_open=True, highlighted_weapon="SOCOM")
    assert (op.phase, op.buttons) == ("RELEASE_TRAY", frozenset())
    state, op = inventory_step(policy, state, 5, weapon_tray_open=False, equipped_weapon="SOCOM")
    assert op.phase == "VERIFY_HUD"
    state, op = inventory_step(policy, state, 5, weapon_tray_open=False, equipped_weapon="SOCOM")
    assert op.phase == "HOLD"
    state, op = inventory_step(policy, state, 6, weapon_tray_open=False, equipped_weapon="SOCOM")
    assert op.phase == "READY"
    state, op = inventory_step(policy, state, 7, t=5.0, weapon_tray_open=False, equipped_weapon="SOCOM")
    assert op.phase == "READY"


def test_inventory_has_nonrenewing_deadline_and_aborts_on_cursor_wrap():
    policy = InventoryPolicy(timeout_s=1)
    state, _ = inventory_step(policy, InventoryState(), 1, weapon_tray_open=False)
    state, _ = inventory_step(policy, state, 2, weapon_tray_open=True, highlighted_weapon="FAMAS")
    state, _ = inventory_step(policy, state, 3, weapon_tray_open=True, highlighted_weapon="PSG1")
    state, op = inventory_step(policy, state, 4, weapon_tray_open=True, highlighted_weapon="FAMAS")
    assert op.phase == "ABORT" and not op.buttons

    state, _ = inventory_step(policy, InventoryState(), 1, weapon_tray_open=False)
    state, _ = inventory_step(policy, state, 2, t=0.9, weapon_tray_open=False)
    state, op = inventory_step(policy, state, 3, t=1.11, weapon_tray_open=False)
    assert op.phase == "ABORT" and not op.buttons


def test_inventory_does_not_blindly_open_tray_and_prioritizes_ration():
    policy = InventoryPolicy()
    obs, now = observation(1, weapon_tray_open=False, equipped_weapon="FAMAS")
    _, op = policy.step(InventoryState(), obs, now, target="SOCOM")
    assert not op.buttons
    obs, now = observation(
        2, snake_life=0.23, ration_count=1, weapon_tray_open=False, item_tray_open=False, equipped_item="CARD_LV5"
    )
    state, op = policy.step(InventoryState(), obs, now, target="SOCOM")
    assert state.target == "RATION" and op.buttons == {"LEFT_SHOULDER"}


def aim(**overrides):
    facts = {
        "equipped_weapon": "SOCOM",
        "ammo_mag": 7,
        "ammo_reserve": 20,
        "clear_los": True,
        "protected_target_clear": True,
        "aim_ready": True,
        "snake_position": (10, 10),
        "target_position": (30, 30),
    } | overrides
    obs, now = observation(1, **facts)
    return CombatAimPolicy().step(obs, now, weapon="SOCOM")


@pytest.mark.parametrize(
    "overrides",
    (
        {"ammo_mag": True},
        {"ammo_mag": 0},
        {"clear_los": None},
        {"protected_target": True},
        {"protected_target_clear": None},
        {"equipped_weapon": "FAMAS"},
        {"weapon_tray_open": True},
        {"target_position": Fact((30, 30), 0.99, 0.1, "model", kind="interpreted", frame_seq=1)},
        {"target_position": Fact((30, 30), 0.99, 0.09, "old", frame_seq=0)},
    ),
)
def test_aim_refuses_unknown_or_protected_shot(overrides):
    op = aim(**overrides)
    assert op.phase == "HOLD" and not op.buttons


def test_aim_quantizes_and_only_fires_verified_single_tap():
    move = aim(aim_ready=False)
    assert move.phase == "AIM" and move.buttons == {"DPAD_DOWN", "DPAD_RIGHT"}
    fire = aim()
    assert fire.phase == "FIRE" and fire.buttons == {"WEST"} and fire.hold_ms == 40
    reload = aim(ammo_mag=0, reload_toggle_verified=True)
    assert reload.phase == "RELOAD" and not reload.buttons


def test_scope_correction_is_proportional_bounded_and_requires_fresh_ready_fact():
    policy = CombatAimPolicy()
    facts = {
        "equipped_weapon": "PSG1",
        "ammo_mag": 1,
        "clear_los": True,
        "protected_target_clear": True,
        "aim_ready": True,
        "crosshair_position": (10, 10),
    }
    for seq, position, phase, hold in [(1, (15, 10), "AIM", 20), (2, (200, 10), "AIM", 110), (3, (12, 10), "FIRE", 40)]:
        obs, now = observation(seq, target_position=position, **facts)
        op = policy.step(obs, now, weapon="PSG1", mode="scope")
        assert (op.phase, op.hold_ms) == (phase, hold)
        assert policy.step(obs, now + 0.51, weapon="PSG1", mode="scope").phase == "HOLD"
