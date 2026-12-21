"""What the AI player learned from its own runs: at a scene like this one, which move got it closer, and which did not.

Every move the AI player makes is kept with its outcome (closer, moved, nothing, worse), keyed by a small picture of
the scene. Before each move the player is told what its earlier runs found at a scene like this one. A lookup, not a
trained model, and it lives beside Aether's other local data, never in the repository. It sends nothing to the game.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import numpy as np
from PIL import ImageDraw

STORE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AetherGameCompanion" / "learned"
OUTCOMES = ("closer", "moved", "nothing", "worse")
KEEP = 4000  # scenes kept, newest first to survive
SIMILAR = 0.92  # least likeness of two scenes worth treating as the same place
SEEN = 2  # a move needs this many tries at a place before it is worth mentioning
SIZE = (24, 18)


def path_for(game):
    """One file per game: what worked in one game says nothing about another."""
    name = str(getattr(game, "id", None) or getattr(game, "name", None) or "game")
    return STORE / f"bot-{re.sub(r'[^A-Za-z0-9._-]+', '-', name).strip('-') or 'game'}.jsonl"


def outcome(moved, progress):
    if not moved:
        return "nothing"
    return progress if progress in ("closer", "worse") else "moved"


def key(image):
    """A small normalised picture of the scene; the dot product of two is their likeness. The radar corner moves on its
    own, so it is left out."""
    thumb = image.convert("L").resize(SIZE)
    ImageDraw.Draw(thumb).rectangle((16, 0, SIZE[0] - 1, 5), fill=0)
    values = np.asarray(thumb, dtype=np.float32).ravel()
    values -= values.mean()
    length = float(np.linalg.norm(values))
    return values / length if length else values


class Memory:
    def __init__(self, path=None, keep=KEEP):
        self.path, self.keep = Path(path) if path else None, keep
        self.keys, self.moves, self.results = [], [], []
        if self.path and self.path.is_file():
            try:
                lines = self.path.read_text(encoding="utf-8").splitlines()[-keep:]
            except OSError:
                lines = []
            for line in lines:
                try:
                    row = json.loads(line)
                    vector = np.asarray(row["k"], dtype=np.float32) / 127.0
                    if vector.size == SIZE[0] * SIZE[1] and row["r"] in OUTCOMES:
                        self._add(vector, str(row["m"]), row["r"])
                except (ValueError, KeyError, TypeError):
                    continue
        self._matrix = None

    @property
    def rows(self):
        return len(self.moves)

    def _add(self, vector, move, result):
        length = float(np.linalg.norm(vector))
        self.keys.append(vector / length if length else vector)
        self.moves.append(move)
        self.results.append(result)
        self._matrix = None

    def record(self, image, move, result):
        """Keep one move and what came of it. A full disk loses the line, never the run."""
        vector = key(image)
        if not vector.any():  # a black or flat screen says nothing about where you are
            return
        self._add(vector, move, result)
        if len(self.moves) > self.keep * 1.25:
            drop = len(self.moves) - self.keep
            del self.keys[:drop], self.moves[:drop], self.results[:drop]
            self._matrix = None
            self._rewrite()
            return
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                row = {"k": [int(v) for v in np.round(self.keys[-1] * 127)], "m": move, "r": result}
                with self.path.open("a", encoding="utf-8") as out:
                    out.write(json.dumps(row) + "\n")
            except OSError:
                pass

    def _rewrite(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("w", encoding="utf-8") as out:
                for vector, move, result in zip(self.keys, self.moves, self.results):
                    row = {"k": [int(v) for v in np.round(vector * 127)], "m": move, "r": result}
                    out.write(json.dumps(row) + "\n")
        except OSError:
            pass

    def similar(self, image):
        """Indices of earlier moves made at a scene like this one."""
        vector = key(image)
        if not self.keys or not vector.any():
            return []
        if self._matrix is None:
            self._matrix = np.stack(self.keys)
        return [int(i) for i in np.flatnonzero(self._matrix @ vector >= SIMILAR)]

    def advise(self, image):
        """A line for the model about this scene from earlier runs, or "" when they say nothing."""
        tally = {}
        for i in self.similar(image):
            counts = tally.setdefault(self.moves[i], dict.fromkeys(OUTCOMES, 0))
            counts[self.results[i]] += 1
        good, bad = [], []
        for move, counts in tally.items():
            total = sum(counts.values())
            if total < SEEN:
                continue
            if counts["closer"] * 2 >= total:
                good.append((counts["closer"], total, move))
            elif (counts["nothing"] + counts["worse"]) * 10 >= total * 6:
                bad.append((counts["nothing"] + counts["worse"], total, move))
        if not good and not bad:
            return ""
        parts = [f"{move} got closer {n} of {total} times" for n, total, move in sorted(good, reverse=True)[:2]]
        parts += [f"{move} got nowhere {n} of {total} times" for n, total, move in sorted(bad, reverse=True)[:2]]
        tail = []
        if good:
            tail.append("Prefer what got closer unless the picture shows it is blocked or dangerous.")
        if bad:
            tail.append("Avoid what got nowhere.")
        return "At a scene like this your earlier runs found: " + "; ".join(parts) + ". " + " ".join(tail)
