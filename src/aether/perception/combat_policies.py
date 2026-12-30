"""Pure, observation-gated inventory and aiming for an offline game.

These proposals do not imply that the game accepted input. They carry no physical
bindings and have no Governor, actuator, clipboard, or window access.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Literal

from .combat import CombatObservation

Slot = Literal["weapon", "item"]
AimMode = Literal["third_person", "scope"]


@dataclass(frozen=True)
class Decision:
    phase: str
    buttons: frozenset[str] = frozenset()
    hold_ms: int = 0
    reason: str = ""


@dataclass(frozen=True)
class InventoryState:
    phase: str = "VERIFY_EQUIPPED"
    slot: Slot | None = None
    target: str | None = None
    deadline: float | None = None
    last_frame: int = -1
    cursor_steps: int = 0
    previous_highlight: str | None = None
    initial_highlight: str | None = None
    confirmation_frames: int = 0


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _fraction(value: object) -> float | None:
    if type(value) in (float, int) and 0 <= value <= 1:
        return float(value)
    return None


def _point(value: object) -> tuple[float, float] | None:
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    if not all(type(v) in (int, float) and abs(v) <= 1_000_000 for v in value):
        return None
    return float(value[0]), float(value[1])


def _fresh(obs: CombatObservation, now: float) -> bool:
    return math.isfinite(now) and 0 <= now - obs.captured_at <= 0.5


@dataclass(frozen=True)
class InventoryPolicy:
    max_cursor_steps: int = 12
    timeout_s: float = 3.0
    heal_below: float = 0.30

    def __post_init__(self) -> None:
        if not 1 <= self.max_cursor_steps <= 32 or not 0 < self.timeout_s <= 10 or not 0 < self.heal_below <= 1:
            raise ValueError("invalid inventory limits")

    def step(
        self, state: InventoryState, obs: CombatObservation, now: float, *, target: str, slot: Slot = "weapon"
    ) -> tuple[InventoryState, Decision]:
        """Return one bounded proposal; start a new transaction with InventoryState()."""
        if slot not in ("weapon", "item") or not isinstance(target, str) or not target:
            raise ValueError("an inventory slot and target are required")

        def abort(reason: str) -> tuple[InventoryState, Decision]:
            return replace(state, phase="ABORT"), Decision("ABORT", reason=reason)

        if state.phase == "ABORT":
            return state, Decision("ABORT", reason="transaction already aborted")
        if state.deadline is not None and (not math.isfinite(now) or now >= state.deadline):
            return abort("inventory deadline")
        if not _fresh(obs, now):
            if state.deadline is not None and state.phase != "READY":
                return abort("lost fresh view during inventory transaction")
            return state, Decision("HOLD", reason="stale frame")
        if obs.frame_seq <= state.last_frame:
            return state, Decision("HOLD", reason="no new inventory frame")

        def get(name: str) -> object:
            return obs.get(name, now)

        life, rations = _fraction(get("snake_life")), _count(get("ration_count"))
        heal = life is not None and life < self.heal_below and rations is not None and rations > 0
        if state.slot is not None and state.phase != "READY":
            # Lock the request through a transaction, including a ration interrupt.
            if heal and state.slot == "weapon":
                return abort("low life: release the weapon tray before equipping a ration")
            if (state.slot, state.target) != (slot, target) and (state.slot, state.target) != ("item", "RATION"):
                return abort("inventory request changed mid-transaction")
            assert state.target is not None
            slot, target = state.slot, state.target
        elif heal and slot == "weapon" and get("equipped_item") != "RATION":
            slot, target = "item", "RATION"

        if state.slot != slot or state.target != target or state.phase == "READY":
            state = InventoryState(slot=slot, target=target)

        state = replace(state, last_frame=obs.frame_seq)
        tray_open = get(f"{slot}_tray_open")
        other = get(f"{'item' if slot == 'weapon' else 'weapon'}_tray_open")
        equipped = get(f"equipped_{slot}")
        highlight = get(f"highlighted_{slot}")
        shoulder = "RIGHT_SHOULDER" if slot == "weapon" else "LEFT_SHOULDER"
        if other is not False:
            return abort("other inventory tray closure not verified")

        if state.phase == "VERIFY_EQUIPPED":
            if tray_open is not False:
                return state, Decision("HOLD", reason="tray closure not observed")
            if equipped == target:
                return replace(state, phase="READY", deadline=None), Decision("READY", reason=f"{slot}:{target}")
            state = replace(state, phase="OPEN_TRAY", deadline=now + self.timeout_s)

        if state.phase == "OPEN_TRAY":
            if tray_open is False:
                return state, Decision("OPEN_TRAY", frozenset({shoulder}), 80, "open the requested tray")
            if tray_open is not True:
                return abort("requested tray state unknown")
            state = replace(state, phase="STEP_CURSOR")

        if state.phase == "STEP_CURSOR":
            if tray_open is not True or not isinstance(highlight, str) or not highlight:
                return abort("tray or highlighted slot not verified")
            if highlight == target:
                return replace(state, phase="VERIFY_HUD"), Decision("RELEASE_TRAY", reason="target highlighted")
            if highlight == state.previous_highlight:
                return state, Decision(
                    "STEP_CURSOR", frozenset({shoulder}), 60, "hold tray; await a changed cursor before retrying"
                )
            if state.cursor_steps >= self.max_cursor_steps or highlight == state.initial_highlight:
                return abort("target not observed in one cursor cycle")
            return (
                replace(
                    state,
                    cursor_steps=state.cursor_steps + 1,
                    previous_highlight=highlight,
                    initial_highlight=state.initial_highlight or highlight,
                ),
                Decision("STEP_CURSOR", frozenset({shoulder, "DPAD_DOWN"}), 60, "move one tray slot"),
            )

        if state.phase == "VERIFY_HUD":
            n = state.confirmation_frames + 1 if tray_open is False and equipped == target else 0
            state = replace(state, confirmation_frames=n)
            if n >= 2:
                return replace(state, phase="READY", deadline=None), Decision("READY", reason=f"{slot}:{target}")
            return state, Decision("VERIFY_HUD", reason="await stable equipped icon")
        return abort("invalid inventory phase")


_DIRECTIONS = (
    ("DPAD_RIGHT",),
    ("DPAD_RIGHT", "DPAD_DOWN"),
    ("DPAD_DOWN",),
    ("DPAD_DOWN", "DPAD_LEFT"),
    ("DPAD_LEFT",),
    ("DPAD_LEFT", "DPAD_UP"),
    ("DPAD_UP",),
    ("DPAD_UP", "DPAD_RIGHT"),
)


def _direction(dx: float, dy: float) -> frozenset[str]:
    octant = math.floor(math.atan2(dy, dx) / (math.pi / 4) + 0.5) % 8
    return frozenset(_DIRECTIONS[octant])


@dataclass(frozen=True)
class CombatAimPolicy:
    fire_button: str = "WEST"
    deadzone_px: float = 4.0
    scope_gain_ms_per_px: float = 1.8

    def __post_init__(self) -> None:
        if self.fire_button not in {"SOUTH", "EAST", "WEST", "NORTH"}:
            raise ValueError("fire must name a canonical face button")
        if not 0 < self.deadzone_px <= 20 or not 0 < self.scope_gain_ms_per_px <= 8:
            raise ValueError("invalid aim calibration")

    def step(self, obs: CombatObservation, now: float, *, weapon: str, mode: AimMode = "third_person") -> Decision:
        if mode not in ("third_person", "scope"):
            raise ValueError("unsupported aim mode")
        if not _fresh(obs, now):
            return Decision("HOLD", reason="stale frame")

        def get(name: str) -> object:
            return obs.get(name, now)

        if not isinstance(weapon, str) or not weapon or get("equipped_weapon") != weapon:
            return Decision("HOLD", reason="equipped weapon not verified")
        if get("clear_los") is not True or get("protected_target_clear") is not True or get("protected_target") is True:
            return Decision("HOLD", reason="no verified clear line to an unprotected target")
        if get("weapon_tray_open") is True or get("item_tray_open") is True:
            return Decision("HOLD", reason="inventory tray open")
        ammo = _count(get("ammo_mag"))
        if ammo is None:
            return Decision("HOLD", reason="magazine count unknown")
        if ammo == 0:
            reserve = _count(get("ammo_reserve"))
            if reserve is not None and reserve > 0 and get("reload_toggle_verified") is True:
                return Decision("RELOAD", reason="request a verified bounded reload sequence")
            return Decision("HOLD", reason="cannot reload with verified inputs")
        origin = _point(get("crosshair_position" if mode == "scope" else "snake_position"))
        target = _point(get("target_position"))
        if origin is None or target is None:
            return Decision("HOLD", reason="aim geometry unknown")
        dx, dy = target[0] - origin[0], target[1] - origin[1]
        distance = math.hypot(dx, dy)
        ready = get("aim_ready") is True
        if mode == "scope":
            if distance > self.deadzone_px:
                hold = max(20, min(110, round(self.scope_gain_ms_per_px * distance)))
                return Decision("AIM", _direction(dx, dy), hold, "short proportional scope correction")
        elif distance > 0:
            direction = _direction(dx, dy)
            if not ready:
                return Decision("AIM", direction, 60, "orient toward the observed target")
        else:
            return Decision("HOLD", reason="third-person target and avatar overlap")
        if not ready:
            return Decision("HOLD", reason="aim readiness unknown")
        return Decision("FIRE", frozenset({self.fire_button}), 40, "one observed, ammunition-gated tap")
