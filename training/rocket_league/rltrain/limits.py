"""When a run must save and stop: your word, a step count, hours, or dollars."""

from __future__ import annotations

import time
from pathlib import Path

from .settings import Budget


class Limits:
    """Time and money for this launch, plus what earlier launches of the same bot already used."""

    def __init__(self, budget: Budget, stop_file: Path, before: dict, max_steps: int | None, clock=time.monotonic):
        self.budget, self.stop_file, self.max_steps, self.clock = budget, stop_file, max_steps, clock
        self.started = clock()
        self.hours_before = float(before.get("hours", 0.0))
        self.dollars_before = float(before.get("dollars", 0.0))
        self.asked_to_stop = False

    @property
    def hours(self) -> float:
        return (self.clock() - self.started) / 3600

    @property
    def dollars(self) -> float:
        return self.dollars_before + self.hours * self.budget.price_per_hour

    def reason(self, steps_this_launch: int = 0) -> str | None:
        if self.asked_to_stop or self.stop_file.exists():
            return "you asked it to stop"
        if self.max_steps and steps_this_launch >= self.max_steps:
            return f"it reached {self.max_steps:,} steps"
        if self.budget.max_hours and self.hours >= self.budget.max_hours:
            return f"it reached the {self.budget.max_hours:g} hour limit"
        if self.budget.max_dollars and self.dollars >= self.budget.max_dollars:
            return f"it reached the ${self.budget.max_dollars:.2f} limit"
        return None
