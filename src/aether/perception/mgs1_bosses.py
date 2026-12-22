"""Pure MGS1 boss policies. Observations in; semantic demands out; never actuate hardware."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import atan2, hypot, isfinite, pi, sqrt

from aether.control.intent import BUTTONS

from .combat import CombatObservation

OCELOT = "v011-revolver-ocelot-1"
MANTIS = "v028-psycho-mantis-1"
Vector = tuple[float, float]
Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class BossState:
    started_at: float | None = None
    last_now: float = -1.0
    last_frame: int = -1
    last_capture: float = -1.0
    active_seen: bool = False
    missing_count: int = 0
    phase: str = "VERIFY_ENCOUNTER"
    meryl_interrupt_issued: bool = False
    volley_crouch_issued: bool = False


@dataclass(frozen=True)
class BossDemand:
    phase: str
    reason: str
    equip_weapon: str | None = None
    equip_item: str | None = None
    aim: bool = False
    move: Vector | None = None  # Unit vector: x right and y down.
    buttons: frozenset[str] = frozenset()
    hold_ms: int = 0
    complete: bool = False
    terminal: bool = False


def _number(value: object) -> bool:
    return type(value) in (int, float) and isfinite(value)


def _vector(value: object) -> Vector | None:
    if not isinstance(value, (tuple, list)) or len(value) != 2 or not all(map(_number, value)):
        return None
    return (float(value[0]), float(value[1]))


def _direction(vector: object) -> Vector | None:
    point = _vector(vector)
    if point is None:
        return None
    length = hypot(*point)
    return (point[0] / length, point[1] / length) if isfinite(length) and length > 0 else None


def _octant(candidate: object) -> Vector | None:
    vector = _direction(candidate)
    if vector is None:
        return None
    diagonal = 1.0 / sqrt(2.0)
    directions = (
        (1.0, 0.0),
        (diagonal, diagonal),
        (0.0, 1.0),
        (-diagonal, diagonal),
        (-1.0, 0.0),
        (-diagonal, -diagonal),
        (0.0, -1.0),
        (diagonal, -diagonal),
    )
    return directions[round(atan2(vector[1], vector[0]) / (pi / 4.0)) % 8]


def _intersects_segment(start: Vector, end: Vector, rect: Rect) -> bool:
    """Closed, axis-aligned box/slab test. Touching the fence counts as crossing."""
    lo, hi = 0.0, 1.0
    for a, b, low, high in zip(start, end, rect[:2], rect[2:]):
        if b == a:
            if not low <= a <= high:
                return False
            continue
        x, y = sorted(((low - a) / (b - a), (high - a) / (b - a)))
        lo, hi = max(lo, x), min(hi, y)
        if lo > hi:
            return False
    return True


@dataclass(frozen=True)
class BossPolicy:
    """One boss attempt. Timeout and no-go geometry are supplied by the host/game pack."""

    visit_id: str
    timeout_s: float = 90.0
    missing_frames: int = 3
    freshness_s: float = 0.25
    no_go: Rect | None = None
    max_pulse_distance: float | None = None
    meryl_button: str | None = None
    crouch_button: str = "SOUTH"

    def __post_init__(self) -> None:
        if self.visit_id not in (OCELOT, MANTIS):
            raise ValueError("unknown MGS1 boss visit")
        if not all(_number(t) and t > 0 for t in (self.timeout_s, self.freshness_s)):
            raise ValueError("invalid time budget")
        if type(self.missing_frames) is not int or self.missing_frames < 2:
            raise ValueError("victory requires at least two distinct frames")
        if self.no_go is not None:
            if (
                not isinstance(self.no_go, tuple)
                or len(self.no_go) != 4
                or not all(map(_number, self.no_go))
                or self.no_go[0] >= self.no_go[2]
                or self.no_go[1] >= self.no_go[3]
            ):
                raise ValueError("invalid closed no-go box")
        if self.max_pulse_distance is not None:
            if not _number(self.max_pulse_distance) or self.max_pulse_distance <= 0:
                raise ValueError("invalid pulse travel bound")
        for button in (self.crouch_button, self.meryl_button):
            if button is not None and button not in set(BUTTONS) - {"START", "BACK", "GUIDE"}:
                raise ValueError("boss action is not a semantic play button")

    def allowed_motion(self, obs: CombatObservation, now: float, candidate: Vector) -> bool:
        """Check the actual chosen direction, including any aim-policy D-pad correction."""
        if obs.get("boss_path_clear", now, max_age_s=self.freshness_s) is not True:
            return False
        if self.visit_id != OCELOT:
            return _octant(candidate) is not None
        if self.no_go is None or self.max_pulse_distance is None:
            return False
        if obs.get("protected_target_clear", now, max_age_s=self.freshness_s) is not True:
            return False
        origin = _vector(obs.get("snake_position", now, max_age_s=self.freshness_s))
        direction = _octant(candidate)
        if origin is None or direction is None:
            return False
        destination = tuple(a + b * self.max_pulse_distance for a, b in zip(origin, direction))
        return all(map(isfinite, destination)) and not _intersects_segment(origin, destination, self.no_go)

    def step(self, state: BossState, obs: CombatObservation | None, now: float) -> tuple[BossState, BossDemand]:
        def demand(phase: str, reason: str, **kwargs) -> tuple[BossState, BossDemand]:
            return replace(state, phase=phase), BossDemand(phase, reason, **kwargs)

        if state.phase in ("COMPLETE", "RECOVER"):
            return demand(state.phase, "terminal", terminal=True, complete=state.phase == "COMPLETE")
        if not _number(now) or now < state.last_now:
            return demand("RECOVER", "invalid_monotonic_clock", terminal=True)
        started = now if state.started_at is None else state.started_at
        state = replace(state, started_at=started, last_now=now)
        if now - started >= self.timeout_s:
            return demand("RECOVER", "absolute_boss_deadline", terminal=True)
        if (
            obs is None
            or type(obs.frame_seq) is not int
            or not _number(obs.captured_at)
            or not 0 <= now - obs.captured_at <= self.freshness_s
        ):
            state = replace(state, missing_count=0)
            return demand("OBSERVE", "no_fresh_boss_frame")
        if obs.frame_seq == state.last_frame and obs.captured_at == state.last_capture:
            return demand(state.phase, "duplicate_frame")
        if obs.frame_seq <= state.last_frame or obs.captured_at <= state.last_capture:
            state = replace(state, missing_count=0)
            return demand("OBSERVE", "out_of_order_boss_frame")
        if obs.frame_seq != state.last_frame + 1:
            state = replace(state, missing_count=0)
        state = replace(state, last_frame=obs.frame_seq, last_capture=obs.captured_at)

        def fact(name: str):
            return obs.get(name, now, max_age_s=self.freshness_s)

        if self.visit_id == MANTIS:
            blackout = fact("hideo_blackout")
            if blackout is not False:
                state = replace(state, missing_count=0)
                reason = "hideo_blackout_no_stall" if blackout is True else "blackout_state_unknown"
                return demand("HIDEO_HOLD" if blackout is True else "OBSERVE", reason)
            if fact("adapter") != "kbm":
                state = replace(state, missing_count=0)
                return demand("FORCE_KBM_PATH", "keyboard_adapter_not_confirmed")
        hud = fact("boss_hud_present")
        if hud is not True:
            if hud is False and state.active_seen:
                state = replace(state, missing_count=state.missing_count + 1)
                if state.missing_count >= self.missing_frames and fact("boss_victory_cue") is True:
                    return demand("COMPLETE", "sustained_hud_absence_and_story_cue", complete=True, terminal=True)
                return demand("VERIFY_VICTORY", "await_independent_story_cue_and_hud_absence")
            state = replace(state, missing_count=0)
            return demand("VERIFY_ENCOUNTER", "boss_hud_unknown_or_never_observed")
        state = replace(state, active_seen=True, missing_count=0)

        if self.visit_id == MANTIS:
            controlled = fact("meryl_controlled")
            if controlled is True:
                if (
                    not state.meryl_interrupt_issued
                    and self.meryl_button is not None
                    and fact("meryl_stun_clear") is True
                    and fact("meryl_in_range") is True
                ):
                    state = replace(state, meryl_interrupt_issued=True)
                    return demand(
                        "HANDLE_MERYL",
                        "verified_nonlethal_interrupt",
                        buttons=frozenset({self.meryl_button}),
                        hold_ms=40,
                    )
                return demand("HANDLE_MERYL", "nonlethal_interrupt_not_verified")
            if controlled is not False:
                return demand("OBSERVE", "meryl_status_unknown")
            state = replace(state, meryl_interrupt_issued=False)
            volley = fact("mantis_volley_active")
            if volley is True:
                if not state.volley_crouch_issued and fact("can_crouch") is True and fact("snake_crouched") is False:
                    state = replace(state, volley_crouch_issued=True)
                    return demand(
                        "DODGE_VOLLEY",
                        "verified_crouch_during_volley",
                        buttons=frozenset({self.crouch_button}),
                        hold_ms=40,
                    )
                return demand("DODGE_VOLLEY", "crouch_not_confirmed")
            if volley is not False:
                return demand("OBSERVE", "volley_status_unknown")
            state = replace(state, volley_crouch_issued=False)
            if fact("equipped_item") != "THERMAL_G":
                return demand("EQUIP_THERMAL", "thermal_goggles_not_confirmed", equip_item="THERMAL_G")
        if fact("equipped_weapon") != "SOCOM":
            return demand("EQUIP_SOCOM", "socom_not_confirmed", equip_weapon="SOCOM")
        if fact("protected_target_clear") is not True:
            return demand("OBSERVE", "protected_actor_not_clear")
        if self.visit_id == OCELOT:
            danger = fact("boss_ricochet_active")
            if danger is not False:
                move = _octant(fact("boss_evasion_delta")) if danger is True else None
                if move is not None and self.allowed_motion(obs, now, move):
                    return demand("EVADE_RICOCHET", "clear_away_from_center", move=move, hold_ms=40)
                return demand("EVADE_RICOCHET", "no_verified_evasion_lane")
            if fact("boss_reload_window") is not True or fact("clear_los") is not True:
                move = _octant(fact("boss_orbit_delta"))
                if move is not None and self.allowed_motion(obs, now, move):
                    return demand("ORBIT_OUTER_LANE", "verified_outer_lane", move=move, hold_ms=40)
                return demand("WAIT_RELOAD_OR_LOS", "no_verified_outer_lane_or_firing_window")
            if self.no_go is None or self.max_pulse_distance is None:
                return demand("WAIT_RELOAD_OR_LOS", "arena_geometry_unverified")
            origin = _vector(fact("snake_position"))
            target = _vector(fact("target_position"))
            if (
                fact("boss_path_clear") is not True
                or origin is None
                or target is None
                or origin == target
                or _intersects_segment(origin, target, self.no_go)
            ):
                return demand("WAIT_RELOAD_OR_LOS", "firing_lane_unverified_or_crosses_center")
        elif fact("clear_los") is not True:
            return demand("OBSERVE", "boss_line_of_sight_unverified")
        return demand("FIRE_BURST", "verified_firing_window", aim=True)
