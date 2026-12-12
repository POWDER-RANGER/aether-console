"""Long holds with a separate safety-check cadence. Pure: no adapter, no clock of its own.

A hold (crawling a pipe, pressing a wall while a patrol passes) can last up to MAX_HOLD_S. The
safety checks run on their own short period the whole time, so a long hold never means slow
reaction to STOP, focus loss, an alert or a scene change. The caller owns the output: it presses
when `begin` returns and releases on the first result from `step` that is not None.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

MAX_HOLD_S = 30.0
DEFAULT_CHECK_S = 0.05


@dataclass(frozen=True)
class HoldSpec:
    action: str
    max_s: float  # hard cap for this hold; never above MAX_HOLD_S
    min_s: float = 0.0  # a release cue is ignored before this
    check_s: float = DEFAULT_CHECK_S  # safety-check period, independent of the hold length
    reason: str = ""

    def __post_init__(self):
        if not self.action:
            raise ValueError("hold needs an action")
        if not 0 < self.max_s <= MAX_HOLD_S:
            raise ValueError(f"max_s must be in (0, {MAX_HOLD_S}]")
        if not 0 <= self.min_s <= self.max_s:
            raise ValueError("min_s must be within [0, max_s]")
        if not 0 < self.check_s <= 0.25:
            raise ValueError("check_s must be in (0, 0.25]")


@dataclass
class HoldRun:
    """One hold in progress. Abort cues are checked before the release cue on every tick."""

    spec: HoldSpec
    aborts: dict[str, Callable[[], bool]]
    release: Callable[[], bool] | None = None
    started: float | None = None
    checks: int = 0
    log: list[tuple[float, str]] = field(default_factory=list)

    def begin(self, now: float) -> float:
        self.started = now
        self.log.append((0.0, f"press {self.spec.action}"))
        return now + self.spec.check_s

    def step(self, now: float) -> str | None:
        """Call at every check. Returns why to release, or None to keep holding."""
        if self.started is None:
            raise RuntimeError("begin() first")
        self.checks += 1
        held = now - self.started
        for name, cue in self.aborts.items():
            if cue():
                return self._end(held, "abort:" + name)
        if self.release is not None and held >= self.spec.min_s and self.release():
            return self._end(held, "released")
        if held >= self.spec.max_s:
            return self._end(held, "cap")
        return None

    def _end(self, held, why):
        self.log.append((round(held, 3), why))
        return why

    @property
    def next_check(self) -> float:
        return self.spec.check_s


def run_hold(spec, aborts, release, clock, sleep, press, release_output):
    """Drive one hold with real callables. Returns (reason, seconds held, checks)."""
    hold = HoldRun(spec, aborts, release)
    press(spec.action)
    try:
        hold.begin(clock())
        while True:
            sleep(spec.check_s)
            why = hold.step(clock())
            if why:
                return why, clock() - hold.started, hold.checks
    finally:
        release_output()
