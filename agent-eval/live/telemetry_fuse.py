"""Fuse exact game state (telemetry.py) into the screen-derived WorldState. Pure: no Windows, no clock.

The screen classifier stays the authority on cutscenes, Codec, black frames and the Continue screen (the game
state does not say those). Where the game says exactly how hunted Snake is, the exact value wins over the pixels:
  alert 3 -> scene "alert", alert 2 -> scene "evasion", alert 0 while the classifier says alert/evasion -> "play".
Jamming (1) is left to the screen. A missing or invalid reading changes nothing, so the agent falls back to the
screen instead of acting on a bad number.
"""

from dataclasses import replace

RADAR_SCENES = ("play", "dock_spawn", "alert", "evasion")
HUNT = {3: "alert", 2: "evasion"}


MOVE_UNITS = 30  # world units of real displacement that count as "Snake moved" (running covers ~3000 per second)
TELEPORT_UNITS = 1500  # a jump this big inside one stage is a door or cutscene, not walking: keep the pixel verdict


def fuse(s, gs, prev=None):
    """Return (WorldState, note). `note` says what the game state changed, for the log.
    With a previous reading in the same stage, the step's `motion` comes from real displacement, not from pixels."""
    if gs is None:
        return s, None
    metrics = dict(s.metrics)
    metrics["tele"] = {"stage": gs.stage, "pos": gs.pos(), "life": gs.life, "alert": gs.alert}
    scene = s.scene
    note = None
    if gs.alert is not None and s.scene in RADAR_SCENES:
        want = HUNT.get(gs.alert)
        if want and s.scene != want:
            scene, note = want, f"game says {want}, screen said {s.scene}"
        elif want is None and gs.alert == 0 and s.scene in ("alert", "evasion"):
            scene, note = "play", f"game says clear, screen said {s.scene}"
    out = replace(s, scene=scene, metrics=metrics)
    if prev is not None and gs.stage and gs.stage == prev.stage:
        d = moved_distance(gs.pos(), prev.pos())
        if d is not None and d < TELEPORT_UNITS:
            metrics["tele_moved"] = round(d, 1)
            from agent_core import MOVE_MOTION

            out = replace(out, motion=max(out.motion, MOVE_MOTION) if d >= MOVE_UNITS else 0.0)
    return out, note


def moved_distance(a, b):
    """World-unit distance between two positions (x, z), or None if either is unknown."""
    if a is None or b is None:
        return None
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
