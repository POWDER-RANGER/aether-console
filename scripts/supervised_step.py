"""The workbench's supervised one-step: portable timing and Governor messages, no Tk or Win32.

aether_console.py schedules these with Tk timers on Windows. Tests drive the same functions
with a fake clock, a real Governor and a synthetic receiver, so the authority sequence
(focus wait, grant, intent, end of step, STOP) is checked on every platform.
"""

import time

from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source

DELEGATION_ID = "one-step"
PRODUCER = "powder-ranger-bot"
FIRST_FOCUS_CHECK_S = 0.030  # delay before the first focus check
FOCUS_RETRY_S = 0.020  # delay between later focus checks
FOCUS_WAIT_S = 0.8  # give up if the verified game window is not in front by then
GRANT_S = 1.1  # the delegation outlives the step so a late tick is denied by the step end, not expiry
STEP_WINDOW_S = 0.85  # the console stops ticking and halts at this point
TICK_S = 0.012  # Tk timer between Governor ticks while stepping
FRAME_MS = 25
FRAMES = 18  # 18 x 25 ms of DPAD_RIGHT, then one explicit neutral frame releases it
TTL_MS = 250


def step_messages(now, seq=None):
    """The exact Governor messages the console sends to start one supervised step right."""
    grant = Delegation(DELEGATION_ID, "driving", now, now + GRANT_S)
    packet = IntentPacket(
        seq=time.monotonic_ns() if seq is None else seq,
        source=Source.REFLEX,
        created_at=now,
        ttl_ms=TTL_MS,
        frames=(GamepadFrame(buttons=frozenset({"DPAD_RIGHT"})),) * FRAMES + (GamepadFrame.neutral(),),
        frame_dt_ms=FRAME_MS,
        delegation_id=DELEGATION_ID,
        producer=PRODUCER,
        note="One supervised step right",
    )
    return [("resume", {}), ("grant", grant.to_dict()), ("intent", packet.to_dict())]


def focus_outcome(now, deadline, same_window, focused):
    """What the console does while waiting for focus: 'abort', 'retry' or 'start'."""
    if not same_window or now > deadline:
        return "abort"
    return "start" if focused else "retry"


def step_finished(now, until, focused):
    """True when the console must stop ticking and halt the Governor."""
    return now >= until or not focused


STATUS_MAX = 72  # the status bar shares one row with the driver and hold hint


def output_unavailable(err):
    """Status-bar text when the virtual controller could not be opened.

    The console used to put the reason only on the message line, which the Game Library's "Demo paused" line
    replaces at once, so the player saw "Output disconnected" with no reason (MSI pass 2026-12-09). This text
    goes in the status bar, which nothing else writes while there is no Governor.
    """
    name = getattr(err, "name", None)
    if isinstance(err, ModuleNotFoundError) and name:
        reason = f"{name} not installed"
    else:
        reason = " ".join(str(err).split()) or type(err).__name__
    text = f"Output unavailable: {reason}"
    return text if len(text) <= STATUS_MAX else text[: STATUS_MAX - 1].rstrip() + "…"
