"""Reads config.toml and rewards.toml, and refuses anything it does not know."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

HOME = Path(__file__).resolve().parent.parent


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Train:
    arena: str = "generated"
    workers: int = 0
    matches_per_worker: int = 8
    device: str = "auto"
    gpu_memory_gb: float = 2.0
    network: tuple[int, ...] = (512, 512, 512)
    decision_ticks: int = 8
    steps_per_update: int = 50_000
    minibatches: int = 16
    epochs: int = 3
    learning_rate: float = 1e-3
    entropy: float = 0.01
    gamma: float = 0.99
    seed: int = 7


@dataclass(frozen=True)
class Checkpoints:
    folder: str = "checkpoints"
    every_steps: int = 1_000_000
    keep: int = 5
    max_total_mb: float = 500.0


@dataclass(frozen=True)
class Budget:
    max_hours: float = 0.0
    price_per_hour: float = 0.0
    max_dollars: float = 0.0


@dataclass(frozen=True)
class Stage:
    name: str = "touch"
    opponent: bool = False
    episode_seconds: float = 10.0
    no_touch_seconds: float = 10.0
    end_on_touch: bool = False
    kickoff_share: float = 0.0
    start_distance: float = 2500.0
    rewards: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class Config:
    train: Train
    checkpoints: Checkpoints
    budget: Budget


def _read(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise SettingsError(f"{path} is missing") from None
    except tomllib.TOMLDecodeError as error:
        raise SettingsError(f"{path.name}: {error}") from None


def _build(kind, values: dict, where: str):
    known = {f.name: f for f in fields(kind)}
    unknown = set(values) - set(known)
    if unknown:
        raise SettingsError(f"{where}: unknown setting {sorted(unknown)}. Known: {sorted(known)}")
    default = kind()
    clean = {}
    for key, value in values.items():
        want = getattr(default, key)
        if isinstance(want, bool) != isinstance(value, bool):
            raise SettingsError(f"{where}.{key}: expected {type(want).__name__}, got {value!r}")
        if isinstance(want, tuple):
            if not isinstance(value, list) or not value or not all(type(v) is int and v > 0 for v in value):
                raise SettingsError(f"{where}.{key}: expected a list of whole numbers above 0")
            value = tuple(value)
        elif isinstance(want, float) and isinstance(value, int):
            value = float(value)
        elif not isinstance(value, type(want)):
            raise SettingsError(f"{where}.{key}: expected {type(want).__name__}, got {value!r}")
        clean[key] = value
    return kind(**clean)


def load_config(path: Path | None = None) -> Config:
    raw = _read(path or HOME / "config.toml")
    unknown = set(raw) - {"train", "checkpoints", "budget"}
    if unknown:
        raise SettingsError(f"config: unknown section {sorted(unknown)}")
    config = Config(
        train=_build(Train, raw.get("train", {}), "train"),
        checkpoints=_build(Checkpoints, raw.get("checkpoints", {}), "checkpoints"),
        budget=_build(Budget, raw.get("budget", {}), "budget"),
    )
    t, c, b = config.train, config.checkpoints, config.budget
    if t.device not in ("auto", "cpu", "cuda"):
        raise SettingsError("train.device: use auto, cpu or cuda")
    if (
        min(t.decision_ticks, t.steps_per_update, t.minibatches, t.epochs, t.matches_per_worker, c.every_steps, c.keep)
        < 1
        or t.workers < 0
    ):
        raise SettingsError("config: counts must be 1 or more (workers may be 0)")
    if not 0 < t.gamma < 1 or t.learning_rate <= 0 or t.gpu_memory_gb <= 0 or c.max_total_mb <= 0:
        raise SettingsError("config: gamma must be between 0 and 1; learning_rate and sizes above 0")
    if min(b.max_hours, b.price_per_hour, b.max_dollars) < 0:
        raise SettingsError("budget: limits cannot be negative")
    if b.max_dollars and not b.price_per_hour:
        raise SettingsError("budget: max_dollars needs price_per_hour, or it could never stop the run")
    return config


def load_stage(name: str, path: Path | None = None) -> Stage:
    from .rewards import REWARDS

    stages = _read(path or HOME / "rewards.toml").get("stages", {})
    if name not in stages:
        raise SettingsError(f"rewards: no stage '{name}'. There are: {sorted(stages)}")
    raw = dict(stages[name])
    weights = raw.pop("rewards", {})
    unknown = set(weights) - set(REWARDS)
    if unknown:
        raise SettingsError(f"rewards ({name}): unknown {sorted(unknown)}. Known: {sorted(REWARDS)}")
    for key, value in weights.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise SettingsError(f"rewards ({name}).{key}: expected a number, got {value!r}")
    if not any(weights.values()):
        raise SettingsError(f"rewards ({name}): every weight is 0, so there is nothing to learn")
    raw["name"] = name
    stage = _build(Stage, raw, f"stages.{name}")
    if not 0 <= stage.kickoff_share <= 1 or min(stage.episode_seconds, stage.no_touch_seconds) <= 0:
        raise SettingsError(f"stages.{name}: kickoff_share is 0 to 1, and times must be above 0")
    return Stage(**{**stage.__dict__, "rewards": {k: float(v) for k, v in weights.items()}})


def worker_count(config: Train) -> int:
    return config.workers or max(1, (os.cpu_count() or 2) - 1)
