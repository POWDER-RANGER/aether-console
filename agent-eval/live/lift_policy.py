"""Dock lift policy: screen cues in, one bounded proposal out. Pure; owns no output.

Success is counted only when a playable Heliport is seen: a ride (no radar or black screen for a
while) followed by several consecutive play frames whose radar differs from the Dock's. Reaching the
lift, boarding or seeing the ride is never success on its own.

What triggers the lift is unsettled (game-packs/mgs1/dock-reference.json, conflict lift_trigger):
by default the policy waits and never presses at a panel. `panel_press=True` adds one knock/use tap at
the panel per arrival wait, for the recording that settles the question.

The lift cue (absent/present) has no detector yet. Observations with lift="unknown" stop the policy
rather than guess.
"""

from dataclasses import dataclass

WAIT, APPROACH, LURE, BOARD, RIDE, CONFIRM, DONE, STOPPED = (
    "wait_for_lift",
    "approach",
    "lure_guard",
    "board",
    "ride",
    "confirm_heliport",
    "done",
    "stopped",
)


@dataclass(frozen=True)
class Cues:
    scene: str  # scene_watch.classify label: play, dock_spawn, alert, continue, black, no_radar
    lift: str = "unknown"  # absent | present | unknown
    guard_in_lift: bool | None = None
    at_lift: bool | None = None  # Snake standing at the lift entrance
    on_lift: bool | None = None
    new_radar: bool = False  # radar picture differs from the Dock's (Heliport candidate)


@dataclass(frozen=True)
class Proposal:
    kind: str  # wait | move | knock | use | hold_still | none
    action: str | None
    reason: str
    release_cue: str | None = None
    abort_cues: tuple[str, ...] = ("alert", "continue", "focus_lost", "stop")
    cap_s: float | None = None


class LiftPolicy:
    def __init__(
        self,
        *,
        approach_action="DPAD_UP",
        wait_cap_s=150.0,
        ride_s=4.0,
        confirm_frames=6,
        max_departures=1,
        panel_press=False,
        frame_s=0.1,
    ):
        if wait_cap_s <= 0 or ride_s <= 0 or confirm_frames < 1 or max_departures < 0 or frame_s <= 0:
            raise ValueError("invalid lift policy bounds")
        self.approach_action = approach_action
        self.wait_cap_s, self.ride_s = wait_cap_s, ride_s
        self.confirm_frames, self.max_departures = confirm_frames, max_departures
        self.panel_press, self.frame_s = panel_press, frame_s
        self.state = WAIT
        self.reason = None
        self.waited_s = self.ride_seen_s = 0.0
        self.confirmed = self.departures = 0
        self.pressed_panel = False
        self.history: list[tuple[str, str]] = []

    def _to(self, state, why):
        if state != self.state:
            self.history.append((state, why))
        self.state = state

    def _stop(self, why):
        self._to(STOPPED, why)
        self.reason = why
        return Proposal("none", None, why)

    def step(self, c: Cues) -> Proposal:
        if self.state in (DONE, STOPPED):
            return Proposal("none", None, self.reason or self.state)
        if c.scene == "continue":
            return self._stop("game over")
        if c.scene == "alert":
            return self._stop("alert: clean baseline stops, evasion is not part of this policy")

        if self.state in (RIDE, CONFIRM):
            return self._ride_or_confirm(c)
        if c.scene in ("black", "no_radar"):
            if self.state == BOARD or c.on_lift:
                self._to(RIDE, "screen left play after boarding")
                return self._ride_or_confirm(c)
            return self._stop(f"unexpected {c.scene} before boarding")
        if c.scene not in ("play", "dock_spawn"):
            return self._stop("unverified scene: " + c.scene)
        if c.lift not in ("absent", "present"):
            return self._stop("lift cue unavailable; no detector for it yet")

        if c.lift == "absent":
            if self.state in (APPROACH, LURE, BOARD):
                self.departures += 1
                if self.departures > self.max_departures:
                    return self._stop("lift left before boarding")
                self.pressed_panel = False
                self._to(WAIT, "lift left; waiting for it again")
            self.waited_s += self.frame_s
            if self.waited_s > self.wait_cap_s:
                return self._stop("lift did not arrive within the wait cap")
            if self.panel_press and c.at_lift and not self.pressed_panel:
                self.pressed_panel = True
                return Proposal("use", "KNOCK", "panel test: one tap at the lift panel", cap_s=0.15)
            return Proposal("wait", None, "hold cover until the lift is present", "lift present", cap_s=self.wait_cap_s)

        # lift present
        if self.state == WAIT:
            self._to(APPROACH, "lift present")
        if c.guard_in_lift:
            self._to(LURE, "guard inside the lift")
            if not c.at_lift:
                return Proposal(
                    "move", self.approach_action, "reach the wall beside the lift door", "at lift", cap_s=3.0
                )
            return Proposal("knock", "KNOCK", "knock so the lift guard steps out", "guard left the lift", cap_s=0.15)
        if c.guard_in_lift is None:
            return Proposal("hold_still", None, "lift guard state unknown; do not walk in", "guard state known")
        if c.on_lift:
            self._to(BOARD, "on the lift")
            return Proposal(
                "hold_still", None, "stand still on the lift until it moves", "screen leaves play", cap_s=10.0
            )
        self._to(APPROACH, "lift clear")
        return Proposal("move", self.approach_action, "walk onto the lift", "on lift", cap_s=3.0)

    def _ride_or_confirm(self, c):
        if c.scene in ("black", "no_radar"):
            self.ride_seen_s += self.frame_s
            self.confirmed = 0
            self._to(RIDE, "riding")
            return Proposal("hold_still", None, "ride and cutscenes; no input", "play with a new radar")
        if c.scene in ("play", "dock_spawn") and self.ride_seen_s >= self.ride_s and c.new_radar:
            self._to(CONFIRM, "new radar after the ride")
            self.confirmed += 1
            if self.confirmed >= self.confirm_frames:
                self._to(DONE, "heliport playable")
                self.reason = "heliport playable"
                return Proposal("none", None, "heliport playable")
            return Proposal("hold_still", None, "confirming the Heliport is playable", "stable new radar")
        if c.scene == "dock_spawn" or (c.scene == "play" and not c.new_radar and self.ride_seen_s >= self.ride_s):
            return self._stop("back in play without a new radar: not a Heliport clear")
        self.confirmed = 0
        return Proposal("hold_still", None, "ride too short to count; still waiting", "play with a new radar")
