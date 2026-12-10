"""Observation-gated Cargo Dock lift policy. Decisions never actuate devices."""

import math
from dataclasses import dataclass
from enum import Enum, auto


class Phase(Enum):
    APPROACH = auto()
    WAIT_OPEN = auto()
    BOARD = auto()
    ACTIVATE = auto()
    RIDE = auto()
    CLEAR = auto()
    RECOVER = auto()


@dataclass(frozen=True)
class Observation:
    frame_id: int
    seen_s: float
    in_cover: bool = False
    lift_open: bool = False
    entrance_clear: bool = False
    on_platform: bool = False
    ascending: bool = False
    heliport_playable: bool = False
    modal: bool = False
    alert: bool = False


@dataclass(frozen=True)
class Decision:
    phase: Phase
    proposal: str | None
    reason: str
    deadline_s: float | None


class LiftPolicy:
    """One attempt; callers must re-establish known state before creating another."""

    def __init__(self, start_s: float, *, cap_s: float, freshness_s: float = 0.25):
        if not all(map(math.isfinite, (start_s, cap_s, freshness_s))) or min(cap_s, freshness_s) <= 0:
            raise ValueError("Finite positive timing budgets required")
        self.deadline_s = start_s + cap_s
        if not math.isfinite(self.deadline_s):
            raise ValueError("Deadline overflow")
        self.freshness_s = freshness_s
        self.phase = Phase.APPROACH
        self.last_frame = -1
        self.last_seen_s = -math.inf
        self.last_now_s = start_s
        self.open_count = 0
        self.open_since = None
        self.clear_count = 0
        self.action_proposed = False

    def step(self, now_s: float, obs: Observation | None) -> Decision:
        def result(reason, proposal=None):
            terminal = self.phase in (Phase.CLEAR, Phase.RECOVER)
            return Decision(self.phase, proposal, reason, None if terminal else self.deadline_s)

        if self.phase in (Phase.CLEAR, Phase.RECOVER):
            return result("terminal")
        if not math.isfinite(now_s) or now_s < self.last_now_s:
            self.phase = Phase.RECOVER
            return result("invalid_clock")
        self.last_now_s = now_s
        if now_s >= self.deadline_s:
            self.phase = Phase.RECOVER
            return result("absolute_deadline")
        if (
            obs is None
            or type(obs.frame_id) is not int
            or obs.frame_id <= self.last_frame
            or not math.isfinite(obs.seen_s)
            or obs.seen_s <= self.last_seen_s
            or not 0 <= now_s - obs.seen_s <= self.freshness_s
        ):
            self.open_count = self.clear_count = 0
            self.open_since = None
            return result("no_fresh_observation")
        self.last_frame, self.last_seen_s = obs.frame_id, obs.seen_s
        if obs.alert:
            self.phase = Phase.RECOVER
            return result("alert")
        if obs.modal:
            self.open_count = self.clear_count = 0
            self.open_since = None
            return result("modal_neutral")
        if self.phase == Phase.APPROACH:
            if not obs.in_cover:
                return result("cover_unconfirmed")
            self.phase = Phase.WAIT_OPEN
        if self.phase == Phase.WAIT_OPEN:
            if not obs.in_cover:
                self.phase = Phase.RECOVER
                return result("cover_lost")
            if not (obs.lift_open and obs.entrance_clear):
                self.open_count = 0
                self.open_since = None
                return result("await_open_clear_lift")
            self.open_count += 1
            if self.open_since is None:
                self.open_since = obs.seen_s
            if self.open_count < 2 or obs.seen_s - self.open_since < 0.10:
                return result("confirm_open_clear_lift")
            self.phase = Phase.BOARD
            return result("boarding_path_confirmed", "BOARD_LIFT")
        if self.phase == Phase.BOARD:
            if not obs.on_platform:
                if not (obs.lift_open and obs.entrance_clear):
                    self.phase = Phase.RECOVER
                    return result("boarding_path_lost")
                return result("await_boarding_ack")
            self.phase = Phase.ACTIVATE
            # Require another fresh frame on the platform before deciding to press.
            return result("boarding_acknowledged")
        if self.phase == Phase.ACTIVATE:
            if not obs.on_platform:
                self.phase = Phase.RECOVER
                return result("platform_unconfirmed")
            if obs.ascending:
                self.phase = Phase.RIDE
                return result("ascent_acknowledged")
            if not self.action_proposed:
                self.action_proposed = True
                return result("stationary_platform", "ACTION")
            return result("await_ascent_ack")
        if self.phase == Phase.RIDE:
            self.clear_count = self.clear_count + 1 if obs.heliport_playable and not obs.on_platform else 0
            if self.clear_count >= 2:
                self.phase = Phase.CLEAR
                return result("playable_heliport_acknowledged")
            return result("await_playable_heliport")
        raise AssertionError(self.phase)
