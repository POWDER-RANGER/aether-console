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

Safe exit (2026-12-11, after a run stopped itself in the flooded pipe and the player character then drowned):
`before_stop(gs, why, now)` is asked by the runner whenever it is about to stop. When oxygen is below full or falling
it answers Action("exit"); the runner then loops `exit_check(gs, now)` (Action "exit" = take one Nav.exit_step, "stop"
= done, `why` says why) for at most EXIT_BUDGET_S. Stops the owner or the OS caused (stop file, focus loss, a refused
frame), a changed stage and a dead player never exit: nothing may be sent then. SYNTHETIC-tested only.
"""

from collections import deque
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
O2_FULL = 1000  # oxygen at or above this counts as full (the game's maximum reads 1024)
O2_FALL_S = 3.0  # window over which a drop counts as falling
O2_FALL_UNITS = 8
EXIT_BUDGET_S = 25.0
EXIT_MISS_S = 1.5
EXIT_SURFACE_Y = -1000  # the exit is not over while the player is reported below this height (matches trail.SURFACE_Y)
# stop reasons that never start an exit (substring match): input is not ours to send, or there is nobody to save
NO_EXIT = (
    "stop_file",
    "focus_loss",
    "refused",
    "exception",
    "no_frames",
    "telemetry",
    "new_scene_candidate",
    "stage changed",
    "game over",
    "no Continue",
    "skipping",
)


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
        self.o2_hist: deque = deque(maxlen=64)  # (now, oxygen)
        self.exit_since = None
        self.exit_miss = None
        self.exit_o2_miss = None

    def _note_o2(self, gs, now):
        o2 = (gs.raw or {}).get("o2") if gs is not None else None
        if o2 is not None:
            self.o2_hist.append((now, o2))
        return o2

    def o2_falling(self, now):
        recent = [o for t, o in self.o2_hist if now - t <= O2_FALL_S]
        return len(recent) >= 2 and recent[0] - recent[-1] >= O2_FALL_UNITS

    def before_stop(self, gs, why, now):
        """Asked when the runner is about to stop for `why`. Action("exit") = run the safe exit first (once only)."""
        if self.exit_since is not None or any(k in str(why) for k in NO_EXIT):
            return Action("stop", why)
        if gs is None or gs.pos() is None or gs.life == 0 or (gs.stage and gs.stage != self.stage):
            return Action("stop", why)
        o2 = self._note_o2(gs, now)
        if o2 is None or (o2 >= O2_FULL and not self.o2_falling(now)):
            return Action("stop", why)
        self.exit_since, self.exit_miss, self.exit_o2_miss = now, None, None
        return Action("exit", f"{why}; oxygen {o2}{' and falling' if self.o2_falling(now) else ''}")

    def exit_check(self, gs, now):
        """During the safe exit: Action("exit") = one more Nav.exit_step; Action("stop") = the exit is over."""
        if self.exit_since is None:
            return Action("stop", "no exit in progress")
        if gs is not None and gs.stage and gs.stage != self.stage:
            return Action("stop", f"exit over: stage changed to {gs.stage}")
        if gs is None or gs.pos() is None:
            self.exit_miss = now if self.exit_miss is None else self.exit_miss
            if now - self.exit_miss > EXIT_MISS_S:
                return Action("stop", "exit over: telemetry lost")
            return Action("exit", "telemetry miss")
        self.exit_miss = None
        if gs.life == 0:
            return Action("stop", "exit over: the player character died")
        o2 = self._note_o2(gs, now)
        if now - self.exit_since > EXIT_BUDGET_S:
            return Action("stop", f"exit over: budget {EXIT_BUDGET_S:.0f} s spent, oxygen {o2}")
        if o2 is None:  # a transient gap is tolerated like a missing position
            self.exit_o2_miss = now if self.exit_o2_miss is None else self.exit_o2_miss
            if now - self.exit_o2_miss > EXIT_MISS_S:
                return Action("stop", "exit over: no oxygen reading")
            return Action("exit", "oxygen reading miss")
        self.exit_o2_miss = None
        below = gs.y is not None and gs.y < EXIT_SURFACE_Y
        if o2 >= O2_FULL and not self.o2_falling(now) and not below:
            return Action("stop", f"exit over: oxygen restored ({o2})")
        return Action("exit", f"oxygen {o2}" + (" (still below the surface)" if below else ""))

    def _fresh(self, seq, now):
        """A label counts only if the capture thread has produced a new frame within the last 2 s."""
        if seq != self.last_seq:
            self.last_seq, self.stale_since = seq, now
        return self.stale_since is not None and now - self.stale_since < 2.0

    def decide(self, gs, label, seq, now):
        fresh = self._fresh(seq, now)
        self._note_o2(gs, now)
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


def run_safe_exit(cause, *, read, gate, exit_step, now, stop_requested, focused, run_move, emit, release, t0=0.0):
    """The runner's bounded safe-exit loop, with every side effect injected so it is testable without the game
    (SYNTHETIC-tested only). Returns None when the gate says no exit is needed, else a dict(cause, started, o2_start,
    result, steps, seconds, o2_end). Never raises; `release()` (neutralise the output) runs on every path out.
    read() -> GameState|None, exit_step(gs) -> Move, now() -> seconds, stop_requested() / focused() -> bool,
    run_move(mv) -> "ok" or why it ended, emit(kind, **fields) logs an event."""
    info = None
    try:
        gs0 = read()
        act0 = gate.before_stop(gs0, cause, now())
        if act0.kind != "exit":
            return None
        t_exit = now()
        info = dict(cause=cause, started=round(t_exit - t0, 2), o2_start=(gs0.raw or {}).get("o2"))
        emit("exit_start", note=act0.why, pos=gs0.pos(), y=gs0.y)
        result, n, last = "loop ended", 0, None
        while True:
            if stop_requested():
                result = "stop_file"
                break
            if not focused():
                result = "focus_loss"
                break
            gs1 = read()
            act1 = gate.exit_check(gs1, now())
            if act1.kind != "exit":
                result = act1.why
                break
            mv1 = exit_step(gs1) if gs1 is not None and gs1.pos() is not None else last
            if mv1 is None or mv1.kind != "move":
                result = mv1.why if mv1 is not None else "no move"
                break
            last, n = mv1, n + 1
            if n % 3 == 1:
                emit(
                    "exit",
                    buttons=sorted(mv1.buttons),
                    why=mv1.why,
                    pos=gs1.pos() if gs1 else None,
                    y=gs1.y if gs1 else None,
                    o2=((gs1.raw or {}).get("o2") if gs1 else None),
                )
            r = run_move(mv1)
            if r != "ok":
                result = r
                break
        gs2 = read()
        info.update(
            result=result,
            steps=n,
            seconds=round(now() - t_exit, 1),
            o2_end=(gs2.raw or {}).get("o2") if gs2 else None,
        )
        emit("exit_end", **info)
        return info
    except Exception as e:  # noqa: BLE001 - an exit failure must not skip the cleanup
        emit("exit_failed", error=f"{type(e).__name__}: {str(e)[:200]}")
        if info is not None:
            info.setdefault("result", f"exception: {type(e).__name__}")
        return info
    finally:
        try:
            release()
        except Exception:  # noqa: BLE001
            pass
