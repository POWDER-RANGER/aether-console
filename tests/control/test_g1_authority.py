"""G1 control authority: output never outlives the STOP, grant or focus state that allowed it.

Each case failed on 290dd3c. "Neutral" means every adapter write from the event on is exactly GamepadFrame()."""

from conftest import FakeClock

from aether.control.adapters import OutputAdapter
from aether.control.governor import Governor
from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source
from aether.control.intent_log import IntentLog
from aether.control.motor import MotorModel, MotorProfile
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch

NEUTRAL = GamepadFrame()
FAST = MotorProfile(reaction_min_ms=0, reaction_max_ms=1, tremor_amp=0, drift_sigma=0)


class Recording(OutputAdapter):
    name = "recording"

    def __init__(self):
        self.writes, self.fail_next = [], False

    def apply(self, frame):
        if self.fail_next:
            self.fail_next = False
            raise OSError("write fault")
        self.writes.append(frame)

    def close(self):
        pass


class Rig:
    def __init__(self, tmp_path, name="a", clock=None):
        self.clock, self.focused, self.seq = clock or FakeClock(), True, 0
        self.pad, self.kill = Recording(), KillSwitch()
        self.gov = Governor(
            GovernorConfig(),
            MotorModel(FAST, seed=1),
            self.pad,
            IntentLog(tmp_path / f"{name}.jsonl"),
            self.kill,
            lambda: self.focused,
            clock=self.clock,
        )

    def grant(self, ident="g1", seconds=60):
        now = self.clock()
        self.gov.handle("grant", Delegation(ident, "full_autopilot", now, now + seconds).to_dict())

    def packet(self, ident="g1"):
        self.seq += 1
        return IntentPacket(
            seq=self.seq,
            source=Source.REFLEX,
            created_at=self.clock(),
            ttl_ms=500,
            frames=(GamepadFrame(ly=1.0),) * 200,
            frame_dt_ms=8.0,
            delegation_id=ident,
        ).to_dict()

    def ticks(self, n):
        start = len(self.pad.writes)
        for _ in range(n):
            self.clock.advance(1 / 120)
            self.gov.tick()
        return self.pad.writes[start:]

    def moving(self, ident="g1"):
        self.grant(ident)
        self.gov.handle("intent", self.packet(ident))
        assert any(f != NEUTRAL for f in self.ticks(60))
        return self


def neutral(frames):
    return all(f == NEUTRAL for f in frames)


def test_stop_during_admission_leaves_nothing_to_resume(tmp_path):
    r = Rig(tmp_path)
    r.grant()
    append = r.gov.log.append

    def trip_at_admission(kind, **fields):
        result = append(kind, **fields)
        if kind == "intent" and fields.get("allow"):
            r.kill.trip("stop")
        return result

    r.gov.log.append = trip_at_admission
    accepted = r.gov.handle("intent", r.packet())
    r.gov.log.append = append
    assert accepted is False and not r.gov.motor.pending()
    c = r.gov.counters()
    assert (c["accepted"], c["denied"]) == (0, 1)
    r.gov.handle("resume", {})
    assert neutral(r.ticks(200))


def test_revoke_mid_hold_is_neutral_at_once(tmp_path):
    r = Rig(tmp_path).moving()
    start = len(r.pad.writes)
    r.gov.handle("revoke", {"id": "g1"})
    r.ticks(100)
    assert neutral(r.pad.writes[start:])


def test_grant_expiry_mid_hold_is_neutral(tmp_path):
    r = Rig(tmp_path)
    r.grant(seconds=0.5)
    r.gov.handle("intent", r.packet())
    r.ticks(70)
    assert neutral(r.ticks(100))


def test_focus_loss_disarms_and_restore_does_not_resume(tmp_path):
    r = Rig(tmp_path).moving()
    r.focused = False
    assert neutral(r.ticks(1))
    r.focused = True
    assert neutral(r.ticks(120))
    r.gov.handle("intent", r.packet())  # the old grant is gone
    assert neutral(r.ticks(60))


def test_focus_lost_before_the_first_write(tmp_path):
    r = Rig(tmp_path)
    r.grant()
    r.gov.handle("intent", r.packet())
    r.focused = False
    assert neutral(r.ticks(200))


def test_command_older_than_the_grant_is_denied_even_with_the_same_id(tmp_path):
    r = Rig(tmp_path)
    r.grant()
    old = r.packet()
    r.clock.advance(0.05)
    restarted = Rig(tmp_path, "b", r.clock)
    restarted.grant()
    assert restarted.gov.handle("intent", old) is False
    assert neutral(restarted.ticks(100))


def test_a_revoked_grant_id_is_never_accepted_again(tmp_path):
    r = Rig(tmp_path)
    r.grant()
    r.gov.handle("revoke", {"id": "g1"})
    r.grant()
    r.clock.advance(0.01)
    assert r.gov.handle("intent", r.packet()) is False


def test_a_failed_pad_write_disarms(tmp_path):
    r = Rig(tmp_path).moving()
    r.pad.fail_next = True
    try:
        r.ticks(1)
    except OSError:
        pass
    assert r.gov.policy.halted
    assert neutral(r.ticks(100))


def test_counters_are_separate(tmp_path):
    r = Rig(tmp_path).moving()
    r.focused = False
    r.ticks(1)
    r.gov.handle("intent", r.packet())
    c = r.gov.counters()
    assert (c["proposed"], c["accepted"], c["denied"], c["emitted"]) == (2, 1, 1, 1)
    assert c["effect_observed"] is None and c["skill_completed"] is None
    assert c["interventions"] == {}  # a focus loss is not a person
    r.gov.note_effect()
    r.kill.trip("stop key")
    c = r.gov.counters()
    assert c["effect_observed"] == 1 and c["interventions"] == {"stop key": 1}


def test_denied_move_is_not_counted_and_hands_back(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import ai_player

    r = Rig(tmp_path)
    player = ai_player.AIPlayer(r.gov, lambda: None, lambda *_: {})
    player.start()
    r.focused = False
    assert player.send("forward") is None
    assert player.moves_made == 0


def player(r, claims=()):
    r.seq += 1
    return IntentPacket(
        seq=r.seq,
        source=Source.PLAYER,
        created_at=r.clock(),
        ttl_ms=500,
        frames=(GamepadFrame(lx=0.8, rx=1.0),) * 100,
        frame_dt_ms=8.0,
        claims=claims,
    ).to_dict()


def test_revoke_keeps_the_players_shared_claim(tmp_path):
    r = Rig(tmp_path).moving()
    r.gov.handle("intent", player(r, ("lx",)))
    r.ticks(2)
    r.gov.handle("revoke", {"id": "g1", "cause": "player takeback"})
    assert all(f.lx == 0.8 and f.ly == 0 for f in [r.pad.writes[-1], *r.ticks(10)])


def test_revoke_does_not_cut_the_players_own_frames(tmp_path):
    r = Rig(tmp_path).moving()
    r.gov.handle("intent", player(r))
    r.ticks(20)
    r.gov.handle("revoke", {"id": "g1", "cause": "player takeback"})
    assert all(f.rx > 0.5 for f in r.ticks(20))
    c = r.gov.counters()
    assert (c["proposed"], c["accepted"], c["emitted"]) == (1, 1, 1)
    assert c["interventions"] == {"player input": 1}


def test_stop_completes_when_the_neutral_write_fails(tmp_path):
    r = Rig(tmp_path).moving()
    r.pad.fail_next = True
    r.kill.trip("stop")
    assert r.gov.policy.halted and r.gov.output_unknown
    assert neutral(r.ticks(10))


def test_full_player_takeover_ends_the_ai_grant(tmp_path):
    r = Rig(tmp_path).moving()
    r.gov.handle("intent", player(r))
    assert not r.gov.policy.delegations
    r.ticks(300)
    r.gov.handle("intent", r.packet())
    assert neutral(r.ticks(60))


def test_stick_drift_is_not_a_takeover(tmp_path):
    r = Rig(tmp_path).moving()
    drift = IntentPacket(
        seq=999,
        source=Source.PLAYER,
        created_at=r.clock(),
        ttl_ms=200,
        frames=(GamepadFrame(lx=0.05),),
        frame_dt_ms=8.0,
    )
    r.gov.handle("intent", drift.to_dict())
    assert r.gov.policy.delegations


def test_neutral_sent_is_recorded(tmp_path):
    r = Rig(tmp_path).moving()
    r.gov.handle("revoke", {"id": "g1"})
    assert "neutral_sent" in (tmp_path / "a.jsonl").read_text(encoding="utf-8")


def test_the_ai_watches_the_takeover_and_replans_from_it(tmp_path):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    import ai_player

    r = Rig(tmp_path)
    watcher = ai_player.AIPlayer(r.gov, lambda: None, lambda *_: {})
    for _ in range(3):
        watcher.observe_player(GamepadFrame(ly=1.0, buttons=frozenset({"SOUTH"})), "takeover")
    assert watcher.frame_id == 1 and "SOUTH" in watcher.prompt()
    assert not r.pad.writes
