"""SYNTHETIC game-side receiver for offline input-delivery fixtures.

It stands where a game would be: the Governor's output adapter hands it frames, and it moves a
marker one unit for every received frame that holds the configured button. Receipt is recorded
here, after the Governor decided and the adapter was called, so tests can keep the evidence
boundaries apart: intent, Governor decision, adapter call (receipt) and marker movement.

This is not OS input, not a window and not a game. Passing tests here validate the Governor path
and the console's message sequence only.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from aether.control.adapters import OutputAdapter
from aether.control.intent import GamepadFrame


@dataclass(frozen=True)
class Receipt:
    t: float
    buttons: frozenset[str]
    marker: int


@dataclass
class SyntheticReceiver(OutputAdapter):
    clock: Callable[[], float]
    button: str = "DPAD_RIGHT"
    marker: int = 0
    receipts: list[Receipt] = field(default_factory=list)
    closed: bool = False
    name = "synthetic-receiver"

    def apply(self, frame: GamepadFrame) -> None:
        if self.closed:
            raise RuntimeError("receiver closed")
        if self.button in frame.buttons:
            self.marker += 1
        self.receipts.append(Receipt(self.clock(), frame.buttons, self.marker))

    def close(self) -> None:
        self.neutral()
        self.closed = True

    def first_move_at(self) -> float | None:
        return next((r.t for r in self.receipts if self.button in r.buttons), None)

    def last_move_at(self) -> float | None:
        return next((r.t for r in reversed(self.receipts) if self.button in r.buttons), None)

    def moves_after(self, t: float) -> int:
        return sum(1 for r in self.receipts if r.t > t and self.button in r.buttons)

    def last_frame_neutral(self) -> bool:
        return bool(self.receipts) and not self.receipts[-1].buttons
