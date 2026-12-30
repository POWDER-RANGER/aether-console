"""The one shape every practice ground has: a drawn stand-in room, the VR program, or another game.

The learner only ever sees an Observation. It is built on the live tools' own WorldState, so what is learned on one
ground is read the same way on the next. An action is held for `frames_per_decision` GAME frames, never for real
seconds: when a game is sped up, the clock on the wall shrinks and the decision does not.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from world_state import WorldState

# Screen directions as (x, z) in the game's axes: up is -z.
MOVES = {"wait": (0, 0), "up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}
ACTIONS = tuple(MOVES)
OUTCOMES = ("clear", "spotted", "dead", "timeout", "setup_failure")


@dataclass(frozen=True)
class Observation:
    world: WorldState
    goal: tuple | None = None  # (x, z) in world units; None while the goal has not appeared
    clearance: dict = field(default_factory=dict)  # move name -> free distance that way, world units
    frame: int = 0  # game frames since the stage began


@dataclass(frozen=True)
class Step:
    obs: Observation
    events: dict = field(default_factory=dict)  # event name in rewards.json -> how many
    outcome: str | None = None  # one of OUTCOMES when the attempt is over
    frames: int = 0  # game frames that really passed during this decision


class Ground(Protocol):
    name: str
    evidence: str  # SYNTHETIC for a stand-in; what a result on this ground may claim
    frames_per_decision: int
    game_fps: float

    def stages(self) -> list[str]: ...

    def reset(self, stage: str) -> Observation:
        """Start the stage from its beginning. Raises SetupFailure when the start cannot be confirmed."""

    def step(self, action: str) -> Step: ...

    def set_speed(self, factor: float) -> None: ...

    def close(self) -> None: ...


class SetupFailure(RuntimeError):
    """The stage did not start as it should. Logged, never scored as an attempt."""
