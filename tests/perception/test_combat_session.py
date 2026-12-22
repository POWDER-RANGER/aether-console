from types import SimpleNamespace

from aether.control.adapters import DryRunAdapter
from aether.control.governor import Governor
from aether.control.intent import Delegation, GamepadFrame, sign_message, verify_message
from aether.control.intent_log import IntentLog
from aether.control.motor import MotorModel, MotorProfile
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch
from aether.perception.combat import CombatObservation
from aether.perception.combat_session import BUILD_ID, MANTIS, OCELOT, CombatSession, CombatSessionState
from aether.perception.world_state import Fact

KEY = b"test key only" * 4


def observation(seq=1, captured=10.0, visit=OCELOT, adapter="kbm", **extra):
    extra = {"item_tray_open": False, "weapon_tray_open": False} | extra
    return CombatObservation(
        seq,
        captured,
        {
            name: Fact(value, 1.0, captured, "fixture", frame_seq=seq)
            for name, value in dict(build_id=BUILD_ID, visit_id=visit, adapter=adapter, **extra).items()
        },
    )


class OrbitFixture:
    def __init__(self, visit=OCELOT):
        self.visit_id = visit

    def step(self, state, obs, now):
        return state, SimpleNamespace(
            phase="ORBIT",
            reason="verified test lane",
            equip_item=None,
            equip_weapon=None,
            aim=False,
            move=(0, -1),
            buttons=frozenset(),
            hold_ms=80,
            complete=False,
            terminal=False,
        )


def test_guarded_packet_age_sequence_and_neutral():
    s = CombatSession(OrbitFixture())
    args = dict(visit_id=OCELOT, adapter="kbm", delegation_id="owner", producer="trace", seq=1)
    out = s.step(CombatSessionState(), observation(), 10.03, **args)
    kind, body = verify_message(KEY, out.wire(KEY))
    assert kind == "intent"
    assert body["created_at"] == 10
    assert body["ttl_ms"] == 270
    assert body["frames"][0]["buttons"] == ["DPAD_UP"]
    assert body["frames"][-1] == GamepadFrame.neutral().to_dict()
    assert s.step(out.state, observation(), 10.05, **args).packet is None
    assert s.step(out.state, observation(seq=2), 10.05, **args).packet is None
    assert s.step(CombatSessionState(), observation(), 10.30, **args).packet is None


def test_requires_confirmed_binding_and_caller_delegation():
    args = dict(visit_id=MANTIS, adapter="pad", delegation_id="owner", producer="test", seq=1)
    s = CombatSession(OrbitFixture(MANTIS))
    assert s.step(CombatSessionState(), observation(visit=MANTIS, adapter="pad"), 10.01, **args).packet is None
    args.update(adapter="kbm", delegation_id=None)
    assert s.step(CombatSessionState(), observation(visit=MANTIS), 10.01, **args).packet is None


def test_signed_candidate_runs_only_under_real_governor(tmp_path):
    now = [10.02]
    focus = [False]
    adapter = DryRunAdapter()
    kill = KillSwitch(tmp_path / "STOP")
    gov = Governor(
        GovernorConfig(),
        MotorModel(MotorProfile(humanize=False)),
        adapter,
        IntentLog(tmp_path / "combat.jsonl"),
        kill,
        lambda: focus[0],
        clock=lambda: now[0],
    )
    s = CombatSession(OrbitFixture())
    try:
        for seq, (grant, foreground) in enumerate(((False, False), (True, False), (True, True)), 1):
            focus[0] = foreground
            owner = f"owner-{seq}"  # the Governor takes each grant id once, and only frames seen after the grant
            if grant:
                gov.handle_raw(KEY, sign_message(KEY, "grant", Delegation(owner, "combat", now[0]).to_dict()))
            now[0] += 0.02
            out = s.step(
                CombatSessionState(),
                observation(seq=seq, captured=now[0] - 0.01),
                now[0],
                visit_id=OCELOT,
                adapter="kbm",
                delegation_id=owner,
                producer="test",
                seq=seq,
            )
            gov.handle_raw(KEY, out.wire(KEY))
            frame = gov.tick()
            assert ("DPAD_UP" in frame.buttons) is (grant and foreground)
        assert gov.stats["allowed"] == 1
        assert gov.stats["denied"] == 2
        kill.trip("player stop")
        assert gov.tick() == GamepadFrame.neutral()
    finally:
        gov.close()


def test_real_ocelot_path_permits_fire_only_after_safe_observations():
    from aether.perception.mgs1_bosses import BossPolicy

    session = CombatSession(BossPolicy(OCELOT, no_go=(50, 50, 100, 100), max_pulse_distance=10))
    args = dict(visit_id=OCELOT, adapter="kbm", delegation_id="owner", producer="test", seq=1)
    facts = dict(
        boss_hud_present=True,
        equipped_weapon="SOCOM",
        protected_target_clear=True,
        boss_ricochet_active=False,
        clear_los=True,
        boss_reload_window=True,
        boss_path_clear=True,
        snake_position=(10, 10),
        target_position=(35, 10),
        aim_ready=True,
        ammo_mag=3,
    )
    fired = session.step(CombatSessionState(), observation(**facts), 10.02, **args)
    assert fired.packet.frames[0].buttons == {"WEST"}
    facts["target_position"] = (110, 110)  # crosses the closed Baker/C4 fence
    denied = session.step(CombatSessionState(), observation(**facts), 10.02, **args)
    assert denied.packet is None
    facts["target_position"] = (35, 10)
    facts["ammo_mag"] = 0
    assert session.step(CombatSessionState(), observation(**facts), 10.02, **args).packet is None


def test_real_mantis_does_not_fire_on_blackout_or_possessed_meryl():
    from aether.perception.mgs1_bosses import BossPolicy

    session = CombatSession(BossPolicy(MANTIS))
    args = dict(visit_id=MANTIS, adapter="kbm", delegation_id="owner", producer="test", seq=1)
    facts = dict(
        boss_hud_present=True,
        hideo_blackout=False,
        equipped_item="THERMAL_G",
        equipped_weapon="SOCOM",
        mantis_volley_active=False,
        protected_target_clear=True,
        clear_los=True,
        meryl_controlled=False,
        aim_ready=True,
        ammo_mag=2,
        snake_position=(10, 10),
        target_position=(35, 10),
    )
    ready = session.step(CombatSessionState(), observation(visit=MANTIS, **facts), 10.02, **args)
    assert ready.packet is not None
    for update in ({"hideo_blackout": True}, {"meryl_controlled": True}, {"weapon_tray_open": True}):
        result = session.step(CombatSessionState(), observation(visit=MANTIS, **(facts | update)), 10.02, **args)
        assert result.packet is None
        assert not result.complete


def test_first_equipped_frame_does_not_end_pending_verification():
    from aether.perception.combat_policies import InventoryState
    from aether.perception.mgs1_bosses import BossPolicy

    session = CombatSession(BossPolicy(OCELOT, no_go=(50, 50, 100, 100), max_pulse_distance=10))
    state = CombatSessionState(
        inventory=InventoryState(
            phase="VERIFY_HUD",
            slot="weapon",
            target="SOCOM",
            deadline=11.0,
        )
    )
    facts = dict(
        boss_hud_present=True,
        equipped_weapon="SOCOM",
        protected_target_clear=True,
        boss_ricochet_active=False,
        clear_los=True,
        boss_reload_window=True,
        boss_path_clear=True,
        snake_position=(10, 10),
        target_position=(35, 10),
        aim_ready=True,
        ammo_mag=3,
    )
    args = dict(visit_id=OCELOT, adapter="kbm", delegation_id="owner", producer="test", seq=1)
    a = session.step(state, observation(**facts), 10.02, **args)
    assert a.packet is None and a.state.inventory.phase == "VERIFY_HUD"
    b = session.step(a.state, observation(seq=2, captured=10.03, **facts), 10.04, **args)
    assert b.packet is None and b.state.inventory.phase == "READY"
    c = session.step(b.state, observation(seq=3, captured=10.05, **facts), 10.06, **args)
    assert c.packet is not None
