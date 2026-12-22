"""Compose the MGS1 combat policies without giving them an actuator.

This entry point is for fixture/replay validation until calibrated pixel readers and
bindings exist. The caller owns the observation window, clock and the existing
player delegation. This module never grants, resumes, or changes adapters.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from aether.control.intent import MENU_BUTTONS, GamepadFrame, IntentPacket, Source, sign_message

from .combat import CombatObservation
from .combat_policies import CombatAimPolicy, Decision, InventoryPolicy, InventoryState
from .mgs1_bosses import MANTIS, OCELOT, BossPolicy, BossState

BUILD_ID = "mgs1-gog-2000"
FRAME_MS = 20
MAX_HOLD_MS = 240
TTL_MS = 350


@dataclass(frozen=True)
class CombatSessionState:
    boss: BossState = BossState()
    inventory: InventoryState = InventoryState()
    last_frame: int = -1
    last_capture: float = -1.0
    next_pulse_at: float = -1.0


@dataclass(frozen=True)
class CombatStep:
    state: CombatSessionState
    phase: str
    reason: str
    packet: IntentPacket | None = None
    complete: bool = False
    terminal: bool = False

    def wire(self, key: bytes) -> bytes | None:
        """Encode through the existing signed Governor protocol; no hardware call."""
        return None if self.packet is None else sign_message(key, "intent", self.packet.to_dict())


def _directions(delta: tuple[float, float]) -> frozenset[str]:
    x, y = delta
    if not all(map(math.isfinite, (x, y))) or not (x or y):
        return frozenset()
    directions = (
        ("DPAD_RIGHT",),
        ("DPAD_RIGHT", "DPAD_DOWN"),
        ("DPAD_DOWN",),
        ("DPAD_DOWN", "DPAD_LEFT"),
        ("DPAD_LEFT",),
        ("DPAD_LEFT", "DPAD_UP"),
        ("DPAD_UP",),
        ("DPAD_UP", "DPAD_RIGHT"),
    )
    return frozenset(directions[round(math.atan2(y, x) / (math.pi / 4)) % 8])


class CombatSession:
    def __init__(
        self,
        boss: BossPolicy,
        *,
        inventory: InventoryPolicy | None = None,
        aim: CombatAimPolicy | None = None,
    ) -> None:
        self.boss = boss
        self.inventory = inventory if inventory is not None else InventoryPolicy()
        self.aim = aim if aim is not None else CombatAimPolicy()

    def step(
        self,
        state: CombatSessionState,
        obs: CombatObservation,
        now: float,
        *,
        visit_id: str,
        adapter: str,
        delegation_id: str | None,
        producer: str,
        seq: int,
    ) -> CombatStep:
        if (
            not math.isfinite(now)
            or not 0 <= now - obs.captured_at < TTL_MS / 1000
            or obs.frame_seq <= state.last_frame
            or obs.captured_at <= state.last_capture
        ):
            return CombatStep(state, "HOLD", "stale or replayed frame")
        state = replace(state, last_frame=obs.frame_seq, last_capture=obs.captured_at)
        if (
            visit_id != self.boss.visit_id
            or obs.get("visit_id", now) != visit_id
            or obs.get("build_id", now) != BUILD_ID
            or adapter not in {"kbm", "pad"}
            or obs.get("adapter", now) != adapter
            or (visit_id == MANTIS and adapter != "kbm")
        ):
            return CombatStep(state, "HOLD", "build, visit or adapter not confirmed")

        boss_state, demand = self.boss.step(state.boss, obs, now)
        state = replace(state, boss=boss_state)
        if demand.terminal or demand.complete:
            return CombatStep(state, demand.phase, demand.reason, complete=demand.complete, terminal=demand.terminal)

        action = Decision(demand.phase, demand.buttons, demand.hold_ms, demand.reason)
        inv = state.inventory
        pending = inv.phase in {"OPEN_TRAY", "STEP_CURSOR", "VERIFY_HUD"}
        active_safe = obs.get("boss_hud_present", now) is True and demand.phase not in {
            "HIDEO_HOLD",
            "HANDLE_MERYL",
            "DODGE_VOLLEY",
            "EVADE_RICOCHET",
            "OBSERVE",
            "VERIFY_ENCOUNTER",
            "VERIFY_VICTORY",
            "FORCE_KBM_PATH",
        }
        item = demand.equip_item
        weapon = demand.equip_weapon
        life = obs.get("snake_life", now)
        rations = obs.get("ration_count", now)
        if (
            active_safe
            and type(life) in (float, int)
            and 0 < life < self.inventory.heal_below
            and type(rations) is int
            and rations > 0
            and obs.get("equipped_item", now) != "RATION"
        ):
            item, weapon = "RATION", None
        if pending and not active_safe:
            state = replace(state, inventory=InventoryState())
            return CombatStep(state, "HOLD", "inventory interrupted; release and reacquire")
        if pending and item == "RATION" and inv.slot == "weapon":
            state = replace(state, inventory=InventoryState())
            return CombatStep(state, "HOLD", "low life; release weapon tray before equipping ration")
        if pending or item or weapon:
            target, slot = (inv.target, inv.slot) if pending else (item or weapon, "item" if item else "weapon")
            if inv.phase in {"ABORT", "READY"} and (inv.target, inv.slot) != (target, slot):
                inv = InventoryState()
            assert target is not None and slot is not None
            inv, action = self.inventory.step(inv, obs, now, target=target, slot=slot)
            state = replace(state, inventory=inv)
        elif demand.aim:
            action = self.aim.step(obs, now, weapon="SOCOM")
            move = (
                int("DPAD_RIGHT" in action.buttons) - int("DPAD_LEFT" in action.buttons),
                int("DPAD_DOWN" in action.buttons) - int("DPAD_UP" in action.buttons),
            )
            if visit_id == OCELOT and any(move) and not self.boss.allowed_motion(obs, now, move):
                return CombatStep(state, "HOLD", "aim adjustment would leave the safe lane")
        elif demand.move is not None:
            action = Decision(demand.phase, _directions(demand.move), demand.hold_ms, demand.reason)

        tray_action = action.phase in {"OPEN_TRAY", "STEP_CURSOR"}
        if (
            action.buttons
            and not tray_action
            and (obs.get("item_tray_open", now) is not False or obs.get("weapon_tray_open", now) is not False)
        ):
            return CombatStep(state, "HOLD", "both inventory trays must be observed closed")

        step = CombatStep(state, action.phase, action.reason)
        # Reload is a semantic request until the correct toggle sequence is calibrated.
        # Tray holds are renewable only on new, well-evidenced frames; each proposal
        # ends neutral on its own if the frame stream or producer disappears.
        if not action.buttons:
            return step
        if not delegation_id or not producer or type(seq) is not int or seq < 1:
            return replace(step, reason="existing player delegation and valid producer required")
        if action.buttons & MENU_BUTTONS or type(action.hold_ms) is not int or not 0 < action.hold_ms <= MAX_HOLD_MS:
            return replace(step, reason="invalid combat pulse")
        if not tray_action and now < state.next_pulse_at:
            return replace(step, reason="wait for pulse and neutral frame")
        ticks = max(1, math.ceil(action.hold_ms / FRAME_MS))
        if (now - obs.captured_at) * 1000 + ticks * FRAME_MS >= TTL_MS:
            return replace(step, reason="combat pulse would outlast observation budget")
        frame = GamepadFrame(buttons=action.buttons)
        packet = IntentPacket(
            seq=seq,
            source=Source.REFLEX,
            created_at=obs.captured_at,
            ttl_ms=TTL_MS - ticks * FRAME_MS,
            frames=(frame,) * ticks + (GamepadFrame.neutral(),),
            frame_dt_ms=FRAME_MS,
            delegation_id=delegation_id,
            note=f"mgs1:{visit_id}:{action.phase}:frame={obs.frame_seq}",
            producer=producer,
        )
        next_pulse = now + (ticks + 1) * FRAME_MS / 1000
        return replace(step, packet=packet, state=replace(state, next_pulse_at=next_pulse))
