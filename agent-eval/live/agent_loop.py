"""The live control loop around agent_core: look, decide, act, look again. Pure: no Windows, no clock of its own.

Everything that touches the machine is injected (frames, holds, the Game Over restart, the stop checks), so the
whole loop is tested with fakes in CI and only the thin wiring in agent_runner.py is live-only.

Per step: perceive the newest frame against the frame before the last action, let the agent pick one bounded
action, run it as a hold whose safety checks run every 50 ms, then take the first frame captured afterwards.
Owner rules (2026-12-10): no standing still, no cutscenes, no Codec. The loop never inserts a wait: when the
agent has nothing to press (a cutscene or Codec with no verified skip key) it only waits for the next frame, and
that time is counted and capped so a stuck cutscene ends the run instead of idling for ever.
"""

from __future__ import annotations

from collections.abc import Callable

import agent_core as ac
from telemetry_fuse import fuse

END_STOP_FILE = "stop_file"
END_FOCUS = "focus_loss"


class Loop:
    def __init__(
        self,
        agent: ac.Agent,
        *,
        next_frame: Callable,  # () -> PIL image captured after now, or None
        hold: Callable,  # (action, max_s, release_on_cut, alert_abort, reason) -> (why, held_s)
        restart: Callable,  # () -> bool: tap Continue and confirm the Dock spawn
        classify: Callable,
        motion: Callable,
        watch: Callable,  # () -> reason string to end the run, or None
        clock: Callable,
        log: Callable | None = None,
        progress=None,  # scene_watch.Progress-like: step(t, metrics) -> clear time or None
        goal_stages: tuple = ("d01a", "s01a"),  # game stage names that mean the Heliport was reached
        telemetry: Callable | None = None,  # () -> GameState or None: exact game state, read-only (telemetry.py)
        sleep: Callable | None = None,  # (seconds): a short purposeful wait for patrol timing or a player request
        max_game_overs: int = 2,
        max_idle_s: float = 15.0,
        tail_s: float = 6.0,
    ):
        self.agent, self.next_frame, self.hold, self.restart = agent, next_frame, hold, restart
        self.classify, self.motion, self.watch, self.clock = classify, motion, watch, clock
        self.log = log or (lambda kind, **kw: None)
        self.progress = progress
        self.telemetry = telemetry
        self.goal_stages = goal_stages
        self.prev_gs = None
        self.stage_seen: list = []  # (seconds, stage) each time the game's stage name changes
        self.sleep = sleep or (lambda secs: None)
        self.waits_s = 0.0
        self.max_game_overs, self.max_idle_s, self.tail_s = max_game_overs, max_idle_s, tail_s
        self.game_overs = 0
        self.idle_s = 0.0  # consecutive seconds with nothing to press
        self.idle_total_s = 0.0
        self.steps = 0
        self.holds: list[dict] = []
        self.candidate: float | None = None
        self.why: str | None = None

    def _end(self, why):
        self.why = why
        self.log("stop", why=why)
        return why

    def run(self, first_frame):
        cur, prev, dt = first_frame, None, 0.0
        t0 = self.clock()
        candidate_at = None
        while True:
            why = self.watch()
            if why:
                return self._end(why)
            s = ac.perceive(cur, prev, self.classify, self.motion, dt, self.agent.wants_guards)
            tele_note = None
            if self.telemetry is not None:
                gs = self.telemetry()
                s, tele_note = fuse(s, gs, self.prev_gs)
                self.prev_gs = gs if gs is not None else self.prev_gs
                if gs is not None and gs.stage and (not self.stage_seen or self.stage_seen[-1][1] != gs.stage):
                    self.stage_seen.append((round(self.clock() - t0, 1), gs.stage))
                    self.log("stage", stage=gs.stage)
                    if gs.stage in self.goal_stages and self.candidate is None and len(self.stage_seen) > 1:
                        self.candidate = round(self.clock() - t0, 2)
                        candidate_at = self.clock()
                        self.log(
                            "new_scene_candidate",
                            at=self.candidate,
                            via="game stage name",
                            stage=gs.stage,
                            note="a person must confirm it is playable",
                        )
            if self.progress is not None and self.candidate is None:
                got = self.progress.step(self.clock() - t0, s.metrics)
                if got is not None:
                    self.candidate = got
                    candidate_at = self.clock()
                    self.log("new_scene_candidate", at=round(got, 2), note="a person must confirm it is playable")
            if candidate_at is not None and self.clock() - candidate_at >= self.tail_s:
                return self._end("new_scene_candidate")
            d = self.agent.step(s)
            self.steps += 1
            self.log(
                "decision",
                step=self.agent.index,
                phase=self.agent.phase,
                scene=s.scene,
                motion=round(s.motion, 4),
                stale=s.stale,
                cones=sorted(s.cones),
                wide=sorted(s.wide),
                guards=[list(g[:3]) for g in s.guards[:3]],
                decision=d.kind,
                action=d.action,
                hold_s=round(d.hold_s, 2),
                expect=d.expect,
                reason=d.reason,
                score=round(self.agent.score, 2),
                tele=s.metrics.get("tele"),
                tele_note=tele_note,
            )
            if d.kind == "stop":
                return self._end(d.reason)
            prev, dt = cur, 0.0
            if d.kind == "tap" and d.action == "START":
                self.game_overs += 1
                if self.game_overs > self.max_game_overs:
                    return self._end(f"game over limit ({self.max_game_overs}) reached")
                self.log("game_over", n=self.game_overs)
                if not self.restart():
                    return self._end("no respawn after Continue")
                self.idle_s = 0.0
            elif d.kind == "wait":  # patrol timing or a player request: short, logged, scene-checked every pass
                self.sleep(d.hold_s)
                self.waits_s += d.hold_s
                self.idle_s = 0.0
            elif d.action is None:  # cutscene or Codec, no verified skip key: nothing to press, only watch
                started = self.clock()
                got = self.next_frame()
                spent = self.clock() - started
                self.idle_s += spent
                self.idle_total_s += spent
                self.log("no_input", scene=s.scene, idle_s=round(self.idle_s, 2))
                if self.idle_s > self.max_idle_s:
                    return self._end(f"{s.scene} held the game for {self.idle_s:.0f} s with no skip key")
                if got is None:
                    return self._end("no frames from the game window")
                cur = got
                continue
            else:
                self.idle_s = 0.0
                crawl = d.expect == "cut"
                alert_abort = d.expect in (
                    "moved",
                    "cut",
                    "approach",
                )  # an evasion must not be cut short by the alert itself
                why, held = self.hold(d.action, d.hold_s, crawl, alert_abort, d.reason)
                dt = held
                self.holds.append({"action": d.action, "reason": d.reason, "end": why, "held_s": round(held, 2)})
                if why == "abort:player":  # the player took control mid-move: the runner pauses itself in watch()
                    self.log("player_takeover", action=d.action)
                elif why == "abort:stop":
                    return self._end(END_STOP_FILE)
                if why == "abort:focus":
                    return self._end(END_FOCUS)
                if why.startswith("abort:") and why not in ("abort:scene", "abort:player"):
                    return self._end(why.split(":", 1)[1])
            got = self.next_frame()
            if got is None:
                return self._end("no frames from the game window")
            cur = got
