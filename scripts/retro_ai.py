"""The AI player for the retro shelf. It reads the game's own memory, works out a move and asks the Governor for it.

Only the Governor writes to the game's pad, exactly as with the console's other AI player: a move needs a grant the
player gave, passes the human-like motor limits, and stops on STOP, on any player input and when the game loses focus.
The brains use the game's published rules and never look ahead in a copy of the running game, so a level passed
without cheats is a clean pass.
"""

from __future__ import annotations

import time
import uuid
from collections import deque

from aether.control.adapters import OutputAdapter
from aether.control.governor import Governor
from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source
from aether.control.motor import MotorModel
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch

FRAME_MS = 1000.0 * 70224 / 4194304
NEUTRAL = GamepadFrame.neutral()


def press(*buttons: str, frames: int) -> tuple[GamepadFrame, ...]:
    return (GamepadFrame(buttons=frozenset(buttons)),) * frames


class EmulatorPad(OutputAdapter):
    """The AI's pad inside the emulator. Nothing is created in Windows, so no other game can see it."""

    name = "retro-emulator"

    def __init__(self):
        self.frame = NEUTRAL

    def apply(self, frame: GamepadFrame) -> None:
        self.frame = frame


class LibbetBrain:
    """Magic floor: walk to the nearest move that still leaves a track, until the door opens; then go to the door.

    Rules from the game's source (zlib licence): a cell's low two bits are its shade, and a roll (1 cell) or jump
    (2 cells, with A) is allowed onto the same shade or the next one. A move onto the next shade marks the cell it
    left, once for each direction. Bit 2 marks a dead end: the move onto it counts, then Libbet drops back to the
    entrance, so those moves come last.

    The game sometimes puts the door behind a dead end, where nobody can walk up to it. Such a floor has one way out,
    the game's own "Sink it": make every track there is, the last of them onto a dead end. When no track leads onto
    one, nobody can finish that floor, and the brain says so instead of pressing buttons forever.
    """

    MAP, SIZE = 0xC4A8, 72
    BUTTONS = ("DPAD_RIGHT", "DPAD_LEFT", "DPAD_UP", "DPAD_DOWN")
    STEPS = ((1, 0), (-1, 0), (0, -1), (0, 1))
    SETTLE, GIVE_UP = 0.4, 0.35  # seconds: a roll takes about this long; then try again

    def __init__(self):
        self.moved_at = self.asked_at = None
        self.stuck = None  # why there is nothing left to try
        self.place = None

    @classmethod
    def look(cls, memory):
        """(cells, the eight numbers behind them), or None while no floor is being played."""
        raw = bytes(memory[cls.MAP : cls.MAP + cls.SIZE])
        width, height, x, y, most = raw[64:69]
        playing = 2 <= width <= 8 and 1 <= height <= 8 and most and x < width and y < height
        return (raw[:64], raw[64:]) if playing else None

    def step(self, memory, now):
        """(frames, what for) or None while there is nothing to press."""
        seen = self.look(memory)
        if not seen:
            self.place = None
            return None
        cells, (width, height, x, y, most, score, exit_x, is_open) = seen
        if (x, y) != self.place:
            self.place, self.moved_at, self.asked_at = (x, y), now, None
        if now - self.moved_at < self.SETTLE or (self.asked_at is not None and now - self.asked_at < self.GIVE_UP):
            return None
        move = self.choose(cells, width, height, x, y, exit_x, bool(is_open))
        if move is None:
            if score < most:  # the game is still building the floor
                return None
            self.stuck = "This floor has no way out: the game put its door behind a dead end. Start a new game."
            return None
        self.asked_at = now
        direction, jump = move % 4, move >= 4
        buttons = (self.BUTTONS[direction], "SOUTH") if jump else (self.BUTTONS[direction],)
        return press(*buttons, frames=6) + (NEUTRAL,), f"floor {score}/{most}"

    @classmethod
    def moves(cls, cells, width, height, x, y):
        here = cells[y * 8 + x]
        for move in range(8):
            dx, dy = cls.STEPS[move % 4]
            reach = 2 if move >= 4 else 1
            to_x, to_y = x + dx * reach, y + dy * reach
            if not (0 <= to_x < width and 0 <= to_y < height):
                continue
            there = cells[to_y * 8 + to_x]
            rise = (there - here) & 3
            if rise < 2:
                fresh = rise == 1 and not here & (0x10 << move % 4)
                yield move, to_x, to_y, fresh, bool(there & 4)

    @classmethod
    def choose(cls, cells, width, height, x, y, exit_x, is_open):
        """First move of the shortest way to a fresh track, or to the door once it is open."""
        is_open = is_open and (height == 8 or not cells[exit_x] & 4)
        if is_open and y == 0 and (height == 8 or x == exit_x):
            return 2  # roll up through the door
        seen, queue, last_resort = {(x, y)}, deque([(x, y, None)]), None
        while queue:
            at_x, at_y, first = queue.popleft()
            if is_open and at_y == 0 and (height == 8 or at_x == exit_x) and first is not None:
                return first
            for move, to_x, to_y, fresh, drops in cls.moves(cells, width, height, at_x, at_y):
                start = move if first is None else first
                if drops:
                    if fresh and last_resort is None:
                        last_resort = start
                    continue
                if fresh and not is_open:
                    return start
                if (to_x, to_y) not in seen:
                    seen.add((to_x, to_y))
                    queue.append((to_x, to_y, start))
        return last_resort


BRAINS = {"libbet": LibbetBrain}


class RetroPilot:
    """One grant at a time. The caller's loop calls tick() once a frame and plays the frame it gets back."""

    def __init__(self, machine, log, focus, clock=time.monotonic, seed=None):
        self.machine, self.focus, self.clock = machine, focus, clock
        self.kind = machine.game.get("ai")
        self.pad = EmulatorPad()
        self.gov = Governor(GovernorConfig(), MotorModel(seed=seed), self.pad, log, KillSwitch(), focus, clock)
        self.gov.handle("halt", {"reason": "player control at startup", "count": False})
        self.session, self.turn, self.seq = uuid.uuid4().hex[:8], 0, 0
        self.brain = self.grant = None
        self.note = self.why = ""  # what it is doing; why it gave the game back, when it did so itself

    @property
    def available(self) -> bool:
        return self.kind in BRAINS

    @property
    def playing(self) -> bool:
        return self.grant is not None

    def ready(self) -> bool:
        """Is a level being played right now, so that there is something for an AI player to do?"""
        return self.available and bool(BRAINS[self.kind].look(self.machine.memory))

    def start(self, seconds=900.0) -> None:
        if not self.available:
            raise ValueError("no AI player for this game yet")
        now = self.clock()
        self.turn += 1
        self.brain = BRAINS[self.kind]()
        self.grant = Delegation(f"retro-{self.session}-{self.turn}", "full_autopilot", now, now + seconds)
        self.gov.handle("resume", {})
        self.gov.handle("grant", self.grant.to_dict())
        self.note = self.why = ""

    def stop(self, reason: str, by_player=True) -> None:
        """Queued moves are dropped, not paused. Playing again takes a new grant and a new look at the game."""
        if not self.grant:
            return
        self.gov.handle("halt", {"reason": reason, "count": by_player})
        self.grant = self.brain = None
        self.pad.frame = NEUTRAL

    def tick(self) -> GamepadFrame:
        if not self.grant:
            return NEUTRAL
        now = self.clock()
        if not self.grant.active(now) or self.grant.id not in self.gov.policy.delegations:
            self.stop("the grant ended", by_player=False)
            return NEUTRAL
        move = self.brain.step(self.machine.memory, now)
        if move:
            frames, self.note = move
            self.seq += 1
            packet = IntentPacket(
                seq=self.seq,
                source=Source.PLANNER,
                created_at=now,
                ttl_ms=500,
                frames=frames,
                frame_dt_ms=FRAME_MS,
                producer="aether-retro-ai",
                delegation_id=self.grant.id,
                note=self.note,
            )
            self.gov.handle("intent", packet.to_dict())
        elif getattr(self.brain, "stuck", None):
            why = self.brain.stuck
            self.stop(why, by_player=False)
            self.why = why
            return NEUTRAL
        self.gov.tick()
        return self.pad.frame

    def close(self) -> None:
        self.stop("closing", by_player=False)
        self.gov.close()
