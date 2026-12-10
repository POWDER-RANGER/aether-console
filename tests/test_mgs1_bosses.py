"""Synthetic contracts for the two pixel-observation-only MGS1 boss FSMs."""

from aether.perception.combat import CombatObservation
from aether.perception.mgs1_bosses import MANTIS, OCELOT, BossPolicy, BossState
from aether.perception.world_state import Fact


def obs(seq, at, **values):
    return CombatObservation(seq, at, {k: Fact(v, 0.98, at, f"fixture:{k}", frame_seq=seq) for k, v in values.items()})


def ocelot(**overrides):
    facts = {
        "boss_hud_present": True,
        "clear_los": True,
        "boss_ricochet_active": False,
        "boss_reload_window": True,
        "boss_path_clear": True,
        "protected_target_clear": True,
        "equipped_weapon": "SOCOM",
        "snake_position": (-2, -2),
        "target_position": (2, -2),
    }
    return dict(facts, **overrides)


def mantis(**overrides):
    facts = {
        "boss_hud_present": True,
        "hideo_blackout": False,
        "adapter": "kbm",
        "meryl_controlled": False,
        "mantis_volley_active": False,
        "equipped_item": "THERMAL_G",
        "equipped_weapon": "SOCOM",
        "protected_target_clear": True,
        "clear_los": True,
    }
    return dict(facts, **overrides)


def test_ocelot_positive_fire_demand_and_center_fence():
    p = BossPolicy(OCELOT, no_go=(-1, -1, 1, 1), max_pulse_distance=2)
    _, ready = p.step(BossState(), obs(1, 1.0, **ocelot()), 1.0)
    assert ready.aim and not ready.buttons and ready.phase == "FIRE_BURST"
    center = ocelot(snake_position=(-2, 0), target_position=(2, 0))
    _, blocked = p.step(BossState(), obs(1, 1, **center), 1)
    assert not blocked.aim and blocked.phase == "WAIT_RELOAD_OR_LOS"
    _, blocked = p.step(BossState(), obs(1, 1, **ocelot(protected_target_clear=False)), 1)
    assert not blocked.aim and not blocked.buttons


def test_ocelot_never_trusts_unfenced_or_quantization_shifted_movement():
    p = BossPolicy(OCELOT, no_go=(1, 0, 2, 0.2), max_pulse_distance=3)
    info = ocelot(boss_reload_window=False, snake_position=(0, 0.1), boss_orbit_delta=(1, 0.4))
    frame = obs(1, 1, **info)
    assert not p.allowed_motion(frame, 1, info["boss_orbit_delta"])
    assert p.step(BossState(), frame, 1)[1].move is None
    vertical = obs(1, 1, **dict(info, boss_orbit_delta=(0, 1)))
    assert p.step(BossState(), vertical, 1)[1].move == (0.0, 1.0)
    assert BossPolicy(OCELOT).step(BossState(), vertical, 1)[1].move is None


def test_victory_needs_active_hud_then_contiguous_fresh_absence_plus_story_cue():
    p = BossPolicy(OCELOT)
    state, out = p.step(BossState(), obs(1, 1, boss_hud_present=False, boss_victory_cue=True), 1)
    assert not out.complete
    state, _ = p.step(state, obs(2, 2, boss_hud_present=True), 2)
    missing = dict(boss_hud_present=False)
    frame = obs(3, 3, **missing)
    state, _ = p.step(state, frame, 3)
    state, out = p.step(state, frame, 3.1)
    assert not out.complete and state.missing_count == 1
    for n in (4, 5):
        state, out = p.step(state, obs(n, n, **missing), n)
        assert not out.complete
    state, out = p.step(state, obs(6, 6, **missing, boss_victory_cue=True), 6)
    assert out.complete and out.terminal and out.phase == "COMPLETE"
    _, terminal = p.step(state, obs(7, 7, **ocelot()), 7)
    assert terminal.complete and not terminal.aim


def test_hideo_blackout_is_neutral_and_does_not_renew_absolute_deadline():
    p = BossPolicy(MANTIS, timeout_s=4)
    state, _ = p.step(BossState(), obs(1, 1, **mantis()), 1)
    for n in (2, 3, 4):
        frame = obs(n, n, **mantis(hideo_blackout=True, boss_hud_present=False, boss_victory_cue=True))
        state, out = p.step(state, frame, n)
        assert out.phase == "HIDEO_HOLD" and out.reason == "hideo_blackout_no_stall"
        assert not out.complete and not out.buttons and state.missing_count == 0
    _, out = p.step(state, None, 5)
    assert out.phase == "RECOVER" and out.terminal and not out.complete


def test_mantis_requires_kbm_and_uses_only_verified_interrupts():
    p = BossPolicy(MANTIS, meryl_button="EAST")
    _, pad = p.step(BossState(), obs(1, 1, **mantis(adapter="pad")), 1)
    assert pad.phase == "FORCE_KBM_PATH" and not pad.buttons
    _, thermal = p.step(BossState(), obs(1, 1, **mantis(equipped_item="RATION")), 1)
    assert thermal.equip_item == "THERMAL_G" and not thermal.aim
    _, weapon = p.step(BossState(), obs(1, 1, **mantis(equipped_weapon="FAMAS")), 1)
    assert weapon.equip_weapon == "SOCOM" and not weapon.aim
    controlled = mantis(meryl_controlled=True)
    _, blocked = p.step(BossState(), obs(1, 1, **controlled), 1)
    assert blocked.phase == "HANDLE_MERYL" and not blocked.buttons and not blocked.aim
    clear = dict(controlled, meryl_stun_clear=True, meryl_in_range=True)
    state, action = p.step(BossState(), obs(1, 1, **clear), 1)
    assert action.buttons == {"EAST"} and not action.aim
    _, duplicate = p.step(state, obs(2, 2, **clear), 2)
    assert not duplicate.buttons and not duplicate.aim


def test_mantis_crouch_toggle_is_never_repeated_within_volley():
    p = BossPolicy(MANTIS)
    firing = mantis(mantis_volley_active=True, can_crouch=True, snake_crouched=False)
    state, first = p.step(BossState(), obs(1, 1, **firing), 1)
    state, second = p.step(state, obs(2, 2, **firing), 2)
    assert first.buttons == {"SOUTH"} and not second.buttons
    state, _ = p.step(state, obs(3, 3, **mantis()), 3)
    _, next_volley = p.step(state, obs(4, 4, **firing), 4)
    assert next_volley.buttons == {"SOUTH"}


def test_interpreted_firing_window_and_stale_observation_never_actuate():
    p = BossPolicy(OCELOT, no_go=(-1, -1, 1, 1), max_pulse_distance=2)
    frame = obs(1, 1, **ocelot())
    _, stale = p.step(BossState(), frame, 1.5)
    assert not stale.aim and stale.phase == "OBSERVE"
    facts = {k: Fact(v, 0.98, 1, "fixture", frame_seq=1) for k, v in ocelot().items()}
    facts["boss_reload_window"] = Fact(True, 1, 1, "model", "interpreted", 1)
    _, untrusted = p.step(BossState(), CombatObservation(1, 1, facts), 1)
    assert not untrusted.aim
