"""Pure decisions for the Æther Console's window, play view and output, with no Tk or Win32, so they run in tests.

- ``console_geometry``: the console's opening size and place. It used to be capped at 950x775, which left the play
  view small on any larger screen; it now takes a share of the monitor's work area.
- ``fit_aspect``: the largest rectangle with the game's own aspect ratio that fits the play view, centred. The
  docked and mirrored views use it instead of a fixed 4:3, and nothing is ever stretched out of shape.
- ``output_plan``: which output carries the companion's frames for a game: its input profile's adapter, unless a
  start flag forces the keyboard or a virtual pad.
- ``preflight_line``: one line naming the player's pad, the output and the profile behind it, which controls are not
  sent, and whether the game has focus, so a wrong mapping shows before anything is pressed.
"""

from __future__ import annotations

from dataclasses import dataclass

WORK_SHARE = 0.92  # share of the work area the console opens at
MIN_W, MIN_H = 680, 500
PAD_KINDS = ("x360", "ds4")


def console_geometry(left, top, right, bottom, share=WORK_SHARE):
    """(width, height, x, y) for the console on a monitor whose work area is (left, top, right, bottom)."""
    work_w, work_h = max(1, right - left), max(1, bottom - top)
    width = max(min(MIN_W, work_w), round(work_w * share))
    height = max(min(MIN_H, work_h), round(work_h * share))
    width, height = min(width, work_w), min(height, work_h)
    return width, height, left + (work_w - width) // 2, top + (work_h - height) // 2


def fit_aspect(room_w, room_h, game_w, game_h, margin=4):
    """(x, y, width, height) of the largest game-shaped rectangle inside a room, centred, ``margin`` pixels in."""
    if min(game_w, game_h) <= 0:
        raise ValueError("game size must be positive")
    avail_w, avail_h = max(1, room_w - 2 * margin), max(1, room_h - 2 * margin)
    scale = min(avail_w / game_w, avail_h / game_h)
    width, height = max(1, int(game_w * scale)), max(1, int(game_h * scale))
    return (room_w - width) // 2, (room_h - height) // 2, width, height


@dataclass(frozen=True)
class OutputPlan:
    kind: str  # kbm | x360 | ds4 | none
    reason: str


def output_plan(argv, profile=None, profile_error=None):
    """Which output to use for the attached game. ``profile`` is an InputProfile or None."""
    forced_keys = "--story-keys" in argv or "--keyboard" in argv
    forced_pad = "--ds4" if "--ds4" in argv else ("--pad" if "--pad" in argv else None)
    if forced_keys and forced_pad:
        return OutputPlan("none", "both keyboard and pad output were asked for at start; pick one")
    if forced_keys:
        if profile is None or not profile.bindings:
            why = f" ({profile_error})" if profile_error else ""
            return OutputPlan("none", f"keyboard output needs this game's input profile{why}")
        return OutputPlan("kbm", "keyboard asked for at start")
    if forced_pad:
        return OutputPlan("ds4" if forced_pad == "--ds4" else "x360", f"virtual pad asked for at start ({forced_pad})")
    if profile is not None:
        if profile.adapter == "kbm" and not profile.bindings:
            return OutputPlan("none", "the game's input profile has no keys")
        return OutputPlan(profile.adapter, "the game's input profile")
    why = f"; its input profile could not load ({profile_error})" if profile_error else ""
    return OutputPlan("x360", f"no input profile for this game{why}")


def adapter_text(kind, profile=None):
    if kind == "kbm" and profile is not None:
        return f"keyboard, {len(profile.bindings)} keys ({profile.tested()} tested on the MSI)"
    return {"x360": "virtual Xbox 360 pad", "ds4": "virtual DualShock 4 pad", "kbm": "keyboard"}.get(kind, "none")


def preflight_line(layout, plan, profile=None, focused=None, pad_late=False):
    """One line for the status area; the full detail goes to the run log."""
    parts = [f"Pad: {layout or 'none seen'}", f"Output: {adapter_text(plan.kind, profile)} ({plan.reason})"]
    if plan.kind == "kbm" and profile is not None:
        missing = profile.unmapped_buttons()
        if missing:
            parts.append("Not sent: " + ", ".join(missing))
    if plan.kind in PAD_KINDS and pad_late:
        parts.append("Pad made after the game started; restart the game if it ignores the pad")
    if focused is not None:
        parts.append("Game focused" if focused else "Game not focused: no input is sent")
    return "Preflight • " + " • ".join(parts)
