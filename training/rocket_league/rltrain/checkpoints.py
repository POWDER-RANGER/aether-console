"""Saving, finding and pruning checkpoints. One file each, and it moves between machines as it is."""

from __future__ import annotations

import os
from pathlib import Path

from .policy import Policy
from .settings import HOME, Config

STOP_FILE = "STOP"


def run_folder(config: Config, name: str) -> Path:
    if not name or not all(ch.isalnum() or ch in "-_" for ch in name):
        raise ValueError(f"Bot names use letters, digits, - and _ only, not {name!r}")
    root = Path(config.checkpoints.folder).expanduser()
    return (root if root.is_absolute() else HOME / root) / name


def saved(run: Path) -> list[Path]:
    """Checkpoints, fewest steps first."""
    found = [p for p in run.glob("*.pt") if p.stem.isdigit()] if run.is_dir() else []
    return sorted(found, key=lambda p: int(p.stem))


def newest(run: Path) -> Path | None:
    found = saved(run)
    return found[-1] if found else None


def save(run: Path, steps: int, state: dict, keep: int, max_total_mb: float) -> Path:
    """Write beside, then rename: a power cut or a killed machine never leaves half a checkpoint."""
    import torch

    run.mkdir(parents=True, exist_ok=True)
    path = run / f"{steps:012d}.pt"
    draft = path.with_suffix(".saving")
    torch.save(state, draft)
    os.replace(draft, path)
    prune(run, keep, max_total_mb)
    return path


def load(path: Path) -> dict:
    """Numbers only: a checkpoint cannot carry code, so one from another machine is safe to open."""
    import torch

    return torch.load(path, map_location="cpu", weights_only=True)


def policy(path: Path) -> Policy:
    """The driving half of a checkpoint. Layout: {"facts": {...}, "actor": [[weights, bias], ...], ...}."""
    state = load(path)
    return Policy([(w.float().numpy(), b.float().numpy()) for w, b in state["actor"]], dict(state["facts"]))


def size_mb(paths: list[Path]) -> float:
    return sum(p.stat().st_size for p in paths) / 1e6


def prune(run: Path, keep: int, max_total_mb: float) -> list[Path]:
    """Remove the oldest beyond the count or the size limit. The newest always stays."""
    found, removed = saved(run), []
    while len(found) > 1 and (len(found) > keep or size_mb(found) > max_total_mb):
        removed.append(found.pop(0))
        removed[-1].unlink()
    return removed
