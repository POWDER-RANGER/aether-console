"""SYNTHETIC offline delivery fixture for the workbench's supervised one-step.

The console's real message sequence goes through a real Governor to a SyntheticReceiver on a fake
clock. These tests validate the Governor path and the authority sequence; they are not evidence of
Windows focus, OS input delivery or a game responding.
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import step_fixture  # noqa: E402
import supervised_step as step  # noqa: E402

from aether.control.intent import IntentPacket  # noqa: E402
from aether.control.intent_log import verify_log  # noqa: E402

INTENDED_HOLD = step.FRAMES * step.FRAME_MS / 1000


def run(tmp_path, **kw):
    return step_fixture.run_supervised_step(tmp_path / "events.jsonl", **kw)


def test_messages_match_the_console_contract():
    msgs = step.step_messages(50.0, seq=7)
    assert [m[0] for m in msgs] == ["resume", "grant", "intent"]
    grant, packet = msgs[1][1], IntentPacket.from_dict(msgs[2][1])
    assert grant["id"] == packet.delegation_id == step.DELEGATION_ID and grant["scope"] == "driving"
    assert grant["expires_at"] - grant["granted_at"] == pytest.approx(step.GRANT_S)
    assert packet.seq == 7 and packet.created_at == 50.0 and packet.ttl_ms == step.TTL_MS
    assert [f.buttons for f in packet.frames[:-1]] == [frozenset({"DPAD_RIGHT"})] * step.FRAMES
    assert not packet.frames[-1].buttons, "the packet must release the button itself"
    assert step.GRANT_S > step.STEP_WINDOW_S > INTENDED_HOLD


@pytest.mark.parametrize("seed", range(25))
def test_step_delivers_one_bounded_hold_then_neutral(tmp_path, seed):
    r = run(tmp_path, seed=seed)
    assert r.outcome == "completed"
    assert r.governor.stats["allowed"] == 1 and r.governor.stats["denied"] == 0
    assert r.receiver.marker > 0
    # Motor reaction delay is 120-400 ms; the hold is the packet's 450 ms within one 12 ms tick.
    assert 0.12 - 1e-9 <= r.response_s <= 0.4 + step.TICK_S
    assert INTENDED_HOLD - 2 * step.TICK_S <= r.held_s <= INTENDED_HOLD
    assert r.receiver.last_frame_neutral()
    assert r.receiver.moves_after(r.ended_at) == 0
    assert verify_log(tmp_path / "events.jsonl")[0]


def test_hold_no_longer_depends_on_reaction_time(tmp_path):
    held = {round(run(tmp_path / str(s), seed=s).held_s, 3) for s in range(40)}
    assert max(held) - min(held) <= step.TICK_S + 1e-9


def test_negative_control_without_intent_never_moves(tmp_path):
    clock = step_fixture.FakeClock()
    gov, receiver = step_fixture.make_governor(tmp_path / "events.jsonl", clock, lambda: True)
    for _ in range(100):
        gov.tick()
        clock.advance(step.TICK_S)
    assert receiver.marker == 0 and receiver.first_move_at() is None


def test_focus_never_arrives_aborts_before_any_grant(tmp_path):
    r = run(tmp_path, focus_at=5.0)
    assert r.outcome == "aborted_focus" and r.started_at is None
    assert r.ended_at - r.requested_at == pytest.approx(step.FOCUS_WAIT_S + step.FOCUS_RETRY_S, abs=step.FOCUS_RETRY_S)
    assert r.receiver.marker == 0 and r.governor.stats["allowed"] == 0


def test_late_focus_within_the_wait_still_starts(tmp_path):
    r = run(tmp_path, focus_at=0.5)
    assert r.outcome == "completed" and r.started_at - r.requested_at >= 0.5 and r.receiver.marker > 0


def test_window_identity_change_aborts_the_wait(tmp_path):
    r = run(tmp_path, focus_at=0.3, window_changes_at=0.1)
    assert r.outcome == "aborted_focus" and r.receiver.marker == 0


def test_focus_loss_mid_step_ends_the_step_and_releases(tmp_path):
    r = run(tmp_path, seed=0, focus_lost_at=0.4)
    assert r.outcome == "focus_lost"
    assert r.ended_at - r.requested_at == pytest.approx(0.4, abs=step.TICK_S)
    assert 0 < r.held_s < INTENDED_HOLD
    assert r.receiver.last_frame_neutral() and r.receiver.moves_after(r.ended_at) == 0


@pytest.mark.parametrize("stop_at", [0.05, 0.3, 0.5])
def test_stop_latches_neutral_and_nothing_moves_afterwards(tmp_path, stop_at):
    r = run(tmp_path, seed=0, stop_at=stop_at)
    assert r.outcome == "stopped"
    assert r.receiver.last_frame_neutral() and r.receiver.moves_after(r.ended_at) == 0


def test_after_stop_neither_resume_nor_replay_rearms_output(tmp_path):
    r = run(tmp_path, seed=0, stop_at=0.3)
    gov, clock, receiver = r.governor, r.clock, r.receiver
    replay = step.step_messages(r.started_at, seq=1)[2]
    gov.handle("resume", {})
    gov.handle(*replay)  # same seq, stale and without a live delegation
    fresh = step.step_messages(clock(), seq=2)[2]
    gov.handle(*fresh)  # resume revoked delegations; no new grant
    before = receiver.marker
    for _ in range(100):
        clock.advance(step.TICK_S)
        gov.tick()
    assert receiver.marker == before
    assert gov.stats["denied"] == 2


def test_stale_intent_is_denied(tmp_path):
    clock = step_fixture.FakeClock()
    gov, receiver = step_fixture.make_governor(tmp_path / "events.jsonl", clock, lambda: True)
    messages = step.step_messages(clock(), seq=1)
    clock.advance(step.TTL_MS / 1000 + 0.05)
    for message in messages:
        gov.handle(*message)
    for _ in range(80):
        clock.advance(step.TICK_S)
        gov.tick()
    assert receiver.marker == 0 and gov.stats["denied"] == 1


def test_focus_outcome_and_step_finished_rules():
    assert step.focus_outcome(1.0, 2.0, True, True) == "start"
    assert step.focus_outcome(1.0, 2.0, True, False) == "retry"
    assert step.focus_outcome(2.1, 2.0, True, True) == "abort"
    assert step.focus_outcome(1.0, 2.0, False, True) == "abort"
    assert step.step_finished(1.0, 1.0, True) and step.step_finished(0.5, 1.0, False)
    assert not step.step_finished(0.5, 1.0, True)


@pytest.mark.parametrize(
    ("err", "expected"),
    [
        (
            ModuleNotFoundError("No module named 'vgamepad'", name="vgamepad"),
            "Output unavailable: vgamepad not installed",
        ),
        (OSError("ViGEmBus\n  driver not found"), "Output unavailable: ViGEmBus driver not found"),
        (RuntimeError(""), "Output unavailable: RuntimeError"),
    ],
)
def test_output_unavailable_names_the_reason(err, expected):
    assert step.output_unavailable(err) == expected


def test_output_unavailable_fits_the_status_bar():
    text = step.output_unavailable(OSError("x" * 300))
    assert len(text) <= step.STATUS_MAX and text.endswith("…")
