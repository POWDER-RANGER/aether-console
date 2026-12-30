"""The trained bot as plain numbers: used to watch, to score and to play, with no PyTorch needed."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np


class Policy:
    """A small feed-forward network with a list of 90 driving choices as its output."""

    def __init__(self, layers: list[tuple[np.ndarray, np.ndarray]], meta: dict | None = None):
        self.layers = layers
        self.meta = meta or {}

    @classmethod
    def untrained(cls, sizes: tuple[int, ...], obs_size: int, actions: int, seed: int) -> Policy:
        """Random weights, spread the way PyTorch spreads them: a bot before any lesson."""
        random = np.random.default_rng(seed)
        widths = [obs_size, *sizes, actions]
        layers = []
        for a, b in zip(widths, widths[1:]):
            bound = 1 / np.sqrt(a)
            layers.append((random.uniform(-bound, bound, (b, a)), random.uniform(-bound, bound, b)))
        return cls([(w.astype(np.float32), v.astype(np.float32)) for w, v in layers])

    @classmethod
    def load(cls, path: Path) -> Policy:
        with np.load(path, allow_pickle=False) as data:
            count = len(data.files) // 2
            layers = [(data[f"w{i}"], data[f"b{i}"]) for i in range(count)]
            meta = json.loads(str(data["meta"]))
        return cls(layers, meta)

    def save(self, path: Path) -> None:
        arrays = {}
        for i, (weight, bias) in enumerate(self.layers):
            arrays[f"w{i}"], arrays[f"b{i}"] = weight, bias
        np.savez(path, meta=json.dumps(self.meta), **arrays)

    def scores(self, obs: np.ndarray) -> np.ndarray:
        x = np.asarray(obs, dtype=np.float32)
        for weight, bias in self.layers[:-1]:
            x = np.maximum(x @ weight.T + bias, 0)
        weight, bias = self.layers[-1]
        return x @ weight.T + bias

    def choose(self, obs: np.ndarray, random: np.random.Generator | None = None) -> int:
        """The best-scoring choice, or a weighted draw as in training when given a random source."""
        scores = self.scores(obs)
        if random is None:
            return int(scores.argmax())
        odds = np.exp(scores - scores.max(), dtype=np.float64)
        return int(random.choice(len(odds), p=odds / odds.sum()))
