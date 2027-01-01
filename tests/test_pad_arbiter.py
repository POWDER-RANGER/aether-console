"""The handover arbiter against a recording sink: whose frames land, and the one-neutral rule."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from pad_arbiter import ArbiterOutput, PadArbiter  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402

NEUTRAL = GamepadFrame.neutral()
AI_PRESS = GamepadFrame(buttons=frozenset({"SOUTH"}))
AI_STICK = GamepadFrame(lx=0.8)
HUMAN_PRESS = GamepadFrame(buttons=frozenset({"EAST"}))


def rig():
    sent = []
    arbiter = PadArbiter(release_s=0.4, clock=lambda: 0.0)
    arbiter.bind(sent.append)
    return arbiter, sent


def test_ai_frames_flow_only_under_a_grant():
    arbiter, sent = rig()
    arbiter.apply_ai(AI_PRESS)
    assert sent == [NEUTRAL]  # no grant: the pad hears neutral, never the AI's frame
    arbiter.grant()
    arbiter.apply_ai(AI_PRESS)
    assert sent == [NEUTRAL, AI_PRESS]


def test_the_human_latches_the_instant_they_press_anything():
    arbiter, sent = rig()
    arbiter.grant()
    arbiter.apply_ai(AI_PRESS)
    arbiter.offer_human(HUMAN_PRESS, now=1.0)
    assert sent == [NEUTRAL, AI_PRESS, NEUTRAL, HUMAN_PRESS]  # one neutral, then the human's frame
    arbiter.apply_ai(AI_STICK)
    assert sent[-1] == HUMAN_PRESS  # the Governor's frame no longer lands while the human drives


def test_the_latch_releases_after_the_pad_goes_quiet():
    arbiter, sent = rig()
    arbiter.grant()
    arbiter.offer_human(HUMAN_PRESS, now=1.0)
    arbiter.offer_human(NEUTRAL, now=1.2)  # quiet, but not long enough
    assert arbiter.latched
    arbiter.offer_human(NEUTRAL, now=1.5)
    assert not arbiter.latched
    assert sent[-1] == NEUTRAL
    arbiter.apply_ai(AI_PRESS)
    assert sent[-1] == AI_PRESS  # the AI drives again


def test_a_takeback_puts_exactly_one_neutral_after_the_ais_held_button():
    arbiter, sent = rig()
    arbiter.grant()
    arbiter.apply_ai(AI_PRESS)
    arbiter.revoke("You took control back.")
    arbiter.transition("another stop on top")
    arbiter.revoke("and again")
    assert sent == [NEUTRAL, AI_PRESS, NEUTRAL]  # no stuck SOUTH, and no pile of duplicate neutrals


def test_a_disconnect_mid_latch_goes_neutral_once():
    arbiter, sent = rig()
    arbiter.grant()
    arbiter.offer_human(HUMAN_PRESS, now=1.0)
    arbiter.offer_human(None, now=1.1)
    assert not arbiter.latched
    assert sent == [NEUTRAL, HUMAN_PRESS, NEUTRAL]


def test_close_is_terminal_and_neutral():
    arbiter, sent = rig()
    arbiter.grant()
    arbiter.apply_ai(AI_PRESS)
    arbiter.close()
    arbiter.apply_ai(AI_STICK)
    arbiter.offer_human(HUMAN_PRESS, now=2.0)
    assert sent == [NEUTRAL, AI_PRESS, NEUTRAL]


class FakeInner:
    """An ObservedOutput-shaped stand-in."""

    def __init__(self):
        self.adapter = object()
        self.applied = []
        self.closed = False

    @property
    def plugged(self):
        return True

    def apply(self, frame):
        self.applied.append(frame)

    def unplug(self):
        self.applied.append("unplugged")

    def close(self):
        self.closed = True


def test_the_output_wrapper_delegates_and_routes():
    inner = FakeInner()
    arbiter = PadArbiter(clock=lambda: 0.0)
    out = ArbiterOutput(inner, arbiter)
    assert out.plugged is True
    replacement = object()
    out.adapter = replacement  # plug_ai_pad's swap lands on the wrapped output
    assert inner.adapter is replacement
    out.apply(AI_PRESS)  # no grant yet: neutral reaches the pad
    assert inner.applied == [NEUTRAL]
    arbiter.grant()
    out.apply(AI_PRESS)
    assert inner.applied[-1] == AI_PRESS
    out.unplug()
    assert inner.applied[-1] == "unplugged"
    out.close()
    assert inner.closed and arbiter.closed
