import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent-eval" / "live"))
from lift_policy import LiftPolicy, Observation, Phase  # noqa: E402


def obs(i, **fields):
    return Observation(i, i * 0.125, **fields)


def test_lift_requires_boarding_action_ascent_and_playable_heliport():
    p = LiftPolicy(0, cap_s=5)
    ready = dict(in_cover=True, lift_open=True, entrance_clear=True)
    assert p.step(0.125, obs(1, **ready)).proposal is None
    assert p.step(0.25, obs(2, **ready)).proposal == "BOARD_LIFT"
    assert p.step(0.375, obs(3, on_platform=True)).phase == Phase.ACTIVATE
    assert p.step(0.5, obs(4, on_platform=True)).proposal == "ACTION"
    assert p.step(0.625, obs(5, on_platform=True)).proposal is None
    assert p.step(0.75, obs(6, on_platform=True, ascending=True)).phase == Phase.RIDE
    assert p.step(0.875, obs(7, heliport_playable=True)).phase == Phase.RIDE
    assert p.step(1, obs(8, heliport_playable=True)).phase == Phase.CLEAR


def test_open_but_occupied_and_duplicate_frames_do_not_trigger_board():
    p = LiftPolicy(0, cap_s=2)
    assert not p.step(0.125, obs(1, in_cover=True, lift_open=True)).proposal
    fresh = obs(2, in_cover=True, lift_open=True, entrance_clear=True)
    assert not p.step(0.25, fresh).proposal
    assert not p.step(0.375, fresh).proposal
    assert not p.step(0.5, replace(fresh, frame_id=3, seen_s=0.25)).proposal
    assert p.step(2, None).phase == Phase.RECOVER


def test_modal_clears_ready_evidence_and_never_extends_deadline():
    p = LiftPolicy(0, cap_s=1)
    ready = dict(in_cover=True, lift_open=True, entrance_clear=True)
    p.step(0.125, obs(1, **ready))
    assert p.step(0.25, obs(2, modal=True)).reason == "modal_neutral"
    assert p.step(0.375, obs(3, **ready)).proposal is None
    assert p.step(0.5, obs(4, **ready)).proposal == "BOARD_LIFT"
    assert p.step(0.625, obs(5, on_platform=True)).proposal is None
    decision = p.step(0.75, obs(6, on_platform=True, ascending=True))
    assert decision.phase == Phase.RIDE and decision.proposal is None and decision.deadline_s == 1
    assert p.step(1, obs(8, heliport_playable=True)).phase == Phase.RECOVER


def test_alert_or_stale_picture_never_generates_proposal():
    p = LiftPolicy(0, cap_s=3)
    assert not p.step(0.75, obs(1, in_cover=True, lift_open=True, entrance_clear=True)).proposal
    decision = p.step(0.875, obs(7, alert=True, heliport_playable=True))
    assert decision.phase == Phase.RECOVER and decision.proposal is None
