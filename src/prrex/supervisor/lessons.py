"""Run distillation: turning recorded runs into lessons the next run loads.

The console already records every companion run - steps.jsonl rows with
the screen each move was chosen from, the move, whether the screen
changed afterwards, and the next look's verdict on it (see
scripts/run_log.py). What was missing is the wire back: nothing read
those records when a run ended, so every run started from what the
player had taught by hand.

distill_rows() replays a finished run's rows into (screen, move,
outcome) records in bot_memory's outcome vocabulary - the exact shape
bot_memory.Memory.record consumes - plus a run summary. LessonStore
keeps one distilled lesson per run in the same learned/ folder
bot_memory uses, so the planner of the NEXT run can load recent lessons
before its first move. Screens stay in the run folder; records name
them, and whoever holds a Memory (the console-side brain) opens them.

This module is pure file work: no model, no controller, no network.
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

OUTCOMES = ("closer", "moved", "nothing", "worse")


def learned_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "AetherGameCompanion" / "learned"


def lessons_path() -> Path:
    return learned_dir() / "prrex-lessons.jsonl"


def runs_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "AetherGameCompanion" / "runs"


def read_steps(run_dir) -> list[dict]:
    """The rows of one run's steps.jsonl; unreadable lines are skipped, never fatal."""
    path = Path(run_dir) / "steps.jsonl"
    rows = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return rows
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _outcome(moved: bool | None, progress: str) -> str:
    """bot_memory.outcome's mapping, restated so this module stays dependency-free.

    Where a delta row exists it is followed exactly: the frame beats the
    verdict, so a move that changed nothing is "nothing" whatever the next
    look claimed. Where no delta was recorded, the verdict is the only
    evidence there is and stands alone.
    """
    if moved is False:
        return "nothing"
    if moved is True:
        return progress if progress in ("closer", "worse") else "moved"
    return progress if progress in ("closer", "worse") else "nothing"


def distill_rows(rows: list[dict]) -> tuple[list[dict], dict]:
    """Replay run rows into memory records and a summary.

    A step row's progress is the verdict on the PREVIOUS step's move
    (that is the order the console's player writes them), and the delta
    row after a step says whether that step's move changed the screen.
    So a move's outcome is only known when the next step arrives; the
    last move of a run is judged by its delta alone.
    """
    records: list[dict] = []
    summary = {
        "goal": "",
        "end_reason": "",
        "moves": 0,
        "steps": 0,
        "loops": 0,
        "outcomes": Counter(),
        "no_change": Counter(),
        "unjudged": 0,
    }
    pending: dict | None = None  # the step whose outcome is not known yet

    def finish(step: dict, progress: str) -> None:
        moved = step.get("moved")
        if moved is None and progress not in ("closer", "same", "worse"):
            summary["unjudged"] += 1  # no delta and no verdict: nothing honest to teach from it
            return
        outcome = _outcome(moved, progress)
        summary["outcomes"][outcome] += 1
        if moved is False:
            summary["no_change"][step["intent"]] += 1
        if step.get("screen"):
            records.append({"screen": step["screen"], "move": step["intent"], "outcome": outcome})

    for row in rows:
        kind = row.get("kind")
        if kind == "start":
            summary["goal"] = str(row.get("goal") or "")
        elif kind == "step":
            if pending is not None:
                finish(pending, str(row.get("progress") or "unknown"))
            pending = {"screen": row.get("screen"), "intent": row.get("intent"), "moved": None}
            summary["steps"] += 1
        elif kind == "delta":
            if pending is not None and row.get("intent") == pending["intent"]:
                pending["moved"] = bool(row.get("screen_changed"))
        elif kind == "loop":
            summary["loops"] += 1
        elif kind == "end":
            summary["end_reason"] = str(row.get("reason") or "")
            summary["moves"] = int(row.get("moves") or summary["steps"])
            if pending is not None:
                finish(pending, "unknown")
                pending = None
    if pending is not None:
        finish(pending, "unknown")
    if not summary["moves"]:
        summary["moves"] = summary["steps"]
    summary["outcomes"] = dict(summary["outcomes"])
    summary["no_change"] = dict(summary["no_change"])
    return records, summary


def lesson_text(summary: dict) -> str:
    """One compact, factual lesson from a run summary. No adjectives it cannot back."""
    goal = summary.get("goal") or "(no goal recorded)"
    outcomes = summary.get("outcomes") or {}
    parts = [
        f"Run toward '{goal}' ended ({summary.get('end_reason') or 'no reason recorded'}) "
        f"after {summary.get('moves', 0)} moves: "
        + ", ".join(f"{outcomes.get(name, 0)} {name}" for name in OUTCOMES)
        + "."
    ]
    no_change = summary.get("no_change") or {}
    if no_change:
        move, count = max(no_change.items(), key=lambda kv: kv[1])
        parts.append(f"'{move}' most often changed nothing ({count}x).")
    if summary.get("loops"):
        parts.append(f"The player looped {summary['loops']} time(s).")
    return " ".join(parts)


class LessonStore:
    """One distilled lesson per finished run, newest kept, in bot_memory's folder."""

    def __init__(self, path=None, keep: int = 20):
        self.path = Path(path) if path else lessons_path()
        self.keep = keep

    def _rows(self) -> list[dict]:
        rows = []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return rows
        for line in lines:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and "run" in row:
                rows.append(row)
        return rows

    def has(self, run: str) -> bool:
        return any(row["run"] == run for row in self._rows())

    def add(self, run: str, summary: dict) -> str:
        """Record a run's lesson (once per run folder name); returns the lesson text."""
        lesson = lesson_text(summary)
        if self.has(run):
            return lesson
        rows = self._rows()
        rows.append(
            {
                "run": run,
                "goal": summary.get("goal", ""),
                "lesson": lesson,
                "summary": {k: summary.get(k) for k in ("end_reason", "moves", "steps", "loops")},
            }
        )
        rows = rows[-self.keep :]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        return lesson

    def recent(self, n: int = 3) -> list[str]:
        return [row["lesson"] for row in self._rows()[-n:]][::-1]
