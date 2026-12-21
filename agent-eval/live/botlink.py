"""File link between the Æther Console and the live agent: who drives, what the player typed, what the bot says.

The console (Tk) and the agent runner are separate processes, so they share a small directory instead of threads:
  owner.txt    "bot" or "player". The console writes it (Take Control, Hand Back); the runner only reads it.
  inbox.jsonl  one JSON line per instruction typed in the context box. Append-only; the runner reads from an offset.
  status.json  the runner's newest one-line status for the console to show (atomic replace).
  stop.requested  per-session cooperative stop request. The runner checks it between and during actions.
Pure standard library, no Windows or Tk, so both sides and the tests import it freely.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

BOT, PLAYER = "bot", "player"


class BotLink:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.inbox = self.root / "inbox.jsonl"
        self._owner = self.root / "owner.txt"
        self._status = self.root / "status.json"
        self._stop = self.root / "stop.requested"
        self._offset = 0
        if not self._owner.exists():
            self.set_owner(PLAYER)

    # -- owner ----------------------------------------------------------------------------------
    def set_owner(self, who):
        if who not in (BOT, PLAYER):
            raise ValueError(who)
        tmp = self._owner.with_suffix(".tmp")
        tmp.write_text(who, encoding="utf-8")
        os.replace(tmp, self._owner)

    def owner(self):
        try:
            who = self._owner.read_text(encoding="utf-8").strip()
        except OSError:
            return PLAYER  # unreadable means the player drives: the safe side
        return who if who in (BOT, PLAYER) else PLAYER

    # -- cooperative stop -----------------------------------------------------------------------
    def request_stop(self):
        """Ask this session's runner to neutralize output and exit at its next safety check."""
        tmp = self._stop.with_suffix(".tmp")
        tmp.write_text("stop\n", encoding="utf-8")
        os.replace(tmp, self._stop)

    def clear_stop_request(self):
        """Clear the stop marker before an explicitly started new runner session."""
        try:
            self._stop.unlink()
        except FileNotFoundError:
            pass

    def stop_requested(self):
        try:
            self._stop.stat()
            return True
        except FileNotFoundError:
            return False
        except OSError:
            return True  # if the stop channel cannot be checked, fail closed

    # -- inbox ----------------------------------------------------------------------------------
    def post(self, text, **extra):
        line = json.dumps({"t": round(time.time(), 2), "text": text, **extra}, ensure_ascii=False)
        with self.inbox.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    def read_new(self):
        """Instructions posted since the last call (the runner calls this)."""
        try:
            with self.inbox.open("rb") as f:
                f.seek(self._offset)
                data = f.read()
        except OSError:
            return []
        end = data.rfind(b"\n")
        if end < 0:
            return []  # a half-written line waits for its newline
        self._offset += end + 1
        out = []
        for raw in data[: end + 1].splitlines():
            try:
                out.append(json.loads(raw.decode("utf-8")))
            except ValueError:
                continue
        return out

    # -- status ---------------------------------------------------------------------------------
    def write_status(self, **fields):
        tmp = self._status.with_suffix(".tmp")
        tmp.write_text(json.dumps({"t": round(time.time(), 2), **fields}, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._status)

    def status(self):
        try:
            return json.loads(self._status.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
