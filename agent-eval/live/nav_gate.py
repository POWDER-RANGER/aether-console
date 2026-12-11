"""Pure supervision for nav_runner: decides each loop what the runner may do. No Windows, no clock, no input.

Returns an Action(kind, why):
  nav        run the navigator for this reading
  skip       tap Space once (Codec or a black screen while the player is not moving)
  start      tap START once (game-over screen shown and life is 0)
  wait       do nothing this loop (dead and waiting for the Continue screen, or one telemetry miss)
  respawned  life is back after a death: reset the navigator
  candidate  the game stage name left the start stage
  stop       end the run, `why` says why
Rules from the independent review (2026-12-11): the stage change is checked first; Space is only ever sent for a
Codec/black label with a fresh frame AND a still player (never on the pixel guess `no_radar`); START only on the
Continue screen with life 0 for 3 reads in a row; every waiting loop has a budget; telemetry gaps are tolerated for
MISS_S seconds; the stall clock counts only play time (it restarts after a skip or a respawn).
"""

from dataclasses import dataclass

SKIP_LABELS = ("codec", "black")
PLAY_LABELS = ("play", "dock_spawn", "alert", "evasion")
STALL_S = 15.0
MISS_S = 3.0
SKIP_BUDGET_S = 25.0
DEAD_BUDGET_S = 25.0
DEAD_READS = 3
START_GAP_S = 1.0
MAX_GAME_OVERS = 3
STILL_UNITS = 40


@dataclass(frozen=True)
class Action:
    kind: str
    why: str = ""


def _moved(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


class Gate:
    def __init__(self, stage="s00a"):
        self.stage = stage
        self.game_overs = 0
        self.seen_play = False
        self.dead_reads = 0
        self.dead_since = None
        self.last_start = -1e9
        self.miss_since = None
        self.skip_since = None
        self.last_pos = None
        self.last_move = None
        self.last_seq = None
        self.stale_since = None

    def _fresh(self, seq, now):
        """A label counts only if the capture thread has produced a new frame within the last 2 s."""
        if seq != self.last_seq:
            self.last_seq, self.stale_since = seq, now
        return self.stale_since is not None and now - self.stale_since < 2.0

    def decide(self, gs, label, seq, now):
        fresh = self._fresh(seq, now)
        if gs is not None and gs.stage and gs.stage != self.stage:
            return Action("candidate", f"stage changed to {gs.stage}")
        if gs is None or gs.pos() is None:
            if self.miss_since is None:
                self.miss_since = now
            if now - self.miss_since > MISS_S:
                return Action("stop", f"telemetry lost for {MISS_S:.0f} s")
            return Action("wait", "telemetry miss")
        self.miss_since = None
        if self.last_move is None:
            self.last_move = now
        pos = gs.pos()
        if self.last_pos is None or _moved(pos, self.last_pos) > STILL_UNITS:
            self.last_move = now if self.last_pos is not None else self.last_move
        still = self.last_pos is not None and _moved(pos, self.last_pos) <= STILL_UNITS
        self.last_pos = pos
        if gs.life:
            if self.dead_since is not None:  # came back after a death
                self.dead_reads, self.dead_since = 0, None
                self.last_move = now
                return Action("respawned", "life is back")
            self.dead_reads = 0
            if fresh and label in PLAY_LABELS:
                self.seen_play = True
        else:
            self.dead_reads += 1
            if self.dead_reads < DEAD_READS:
                return Action("wait", "life 0, confirming")
            if self.dead_since is None:
                self.dead_since = now
                if self.seen_play:
                    self.game_overs += 1
                if self.game_overs > MAX_GAME_OVERS:
                    return Action("stop", f"game over limit ({MAX_GAME_OVERS}) reached")
            if now - self.dead_since > DEAD_BUDGET_S:
                return Action("stop", f"no Continue screen within {DEAD_BUDGET_S:.0f} s of life 0")
            if fresh and label == "continue" and now - self.last_start >= START_GAP_S:
                self.last_start = now
                return Action("start", "Continue screen with life 0")
            return Action("wait", "dead, waiting for the Continue screen")
        hunted = gs.alert in (2, 3)
        if fresh and label in SKIP_LABELS and still and not hunted:
            if self.skip_since is None:
                self.skip_since = now
            if now - self.skip_since > SKIP_BUDGET_S:
                return Action("stop", f"skipping for more than {SKIP_BUDGET_S:.0f} s")
            self.last_move = now
            return Action("skip", f"{label} and the player is still")
        self.skip_since = None
        if now - self.last_move > STALL_S:
            return Action("stop", f"no movement for {STALL_S:.0f} s")
        return Action("nav")
