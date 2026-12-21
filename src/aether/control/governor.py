# Ported from POWDER-RANGER/powder-ranger-bot powder_ranger/governor/governor.py at ad15296 (M1; docs/architecture/LEGACY-REFERENCE.md).
"""The Governor: the single path between every decision-maker and the controller.

It runs as its own process. It owns the output adapter; nothing else may.
Messages arrive over a localhost-only ZMQ PULL socket, HMAC-signed with the
session key the launcher created. Every decision is written to the
hash-chained intent log.

Message types (body fields):
  intent    IntentPacket.to_dict()
  grant     Delegation.to_dict()          player grants leeway
  revoke    {"id": str | None}            None = revoke all
  presence  {"how": "voice"|"gaze"|...}   player is here (online-mode check)
  command   {"id", "verb", "target", ...}  a player instruction, logged for attribution
  halt      {"reason": str}
  resume    {}
  shutdown  {}
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from .adapters import OutputAdapter
from .intent import BadSignature, Delegation, GamepadFrame, IntentPacket, verify_message
from .intent_log import IntentLog
from .motor import MotorModel
from .player import is_neutral
from .policy import GovernorConfig, GovernorPolicy
from .safety import KillSwitch

WRITE_FAULT = "output write failed"


class Governor:
    def __init__(
        self,
        cfg: GovernorConfig,
        motor: MotorModel,
        adapter: OutputAdapter,
        log: IntentLog,
        killswitch: KillSwitch,
        focus: Callable[[], bool],
        clock: Callable[[], float] = time.monotonic,
        seal_key: bytes | None = None,
        session_info: dict | None = None,
    ):
        self.cfg = cfg
        self.policy = GovernorPolicy(cfg)
        self.motor = motor
        self.adapter = adapter
        self.log = log
        self.kill = killswitch
        self.focus = focus
        self.clock = clock
        self._lock = threading.RLock()  # policy, queue and pad writes change together
        self._halt_epoch = 0  # bumped by every STOP, before anything waits for the lock
        self._skip_count = False  # a halt whose cause the caller has already counted, or that no person made
        self._owner: str | None = None  # the grant whose output is in the queue
        self._was_focused = False
        self._unemitted = False
        self._ai = dict.fromkeys(("proposed", "accepted", "denied", "emitted"), 0)  # player packets excluded
        self._taken = False  # the player has taken over since the AI last played
        self._effects: int | None = None
        self._skills: int | None = None
        self._interventions: dict[str, int] = {}
        self.output_unknown = False  # a pad write failed: neutral cannot be assumed
        self._claims: dict[str, tuple[object, float]] = {}  # control -> (player value, time)
        self._watchdog_neutral = False
        self.running = True
        self.stats = {"proposed": 0, "allowed": 0, "denied": 0, "emitted": 0, "bad_signature": 0, "malformed": 0}
        self.seal_key = seal_key
        self.kill.on_trip(self._on_trip)
        self.log.append("session_start", adapter=adapter.name, config=vars(cfg), **(session_info or {}))

    # ------------------------------------------------------------------
    def _on_trip(self, reason: str) -> None:
        """STOP barrier. The halt is latched before waiting for the lock, so nothing admitted or queued
        under the old epoch can be scheduled or written; then the queue is flushed and the pad neutralised."""
        self._halt_epoch += 1
        self.policy.halt(reason)
        self.policy.revoke()
        if reason != WRITE_FAULT and not self._skip_count:
            self._count_intervention(reason)
        with self._lock:
            try:
                self._flush()
            except Exception as e:  # STOP still completes; output_unknown is already set
                self.log.append("neutral_failed", error=str(e))
        self.log.append("kill_switch", reason=reason, delegations_revoked=True)

    def _count_intervention(self, cause: str) -> None:
        self._interventions[cause] = self._interventions.get(cause, 0) + 1

    def _apply(self, frame: GamepadFrame) -> None:
        try:
            self.adapter.apply(frame)
        except Exception:
            self.output_unknown = True
            self.log.append("output_unknown")
            if not self.kill.tripped:
                self.kill.trip(WRITE_FAULT)
            raise

    def _flush(self, keep_player: bool = False) -> None:
        """Drop everything queued and write neutral now. Only STOP also drops the player's live claims."""
        if not keep_player:
            self._claims.clear()
        self._owner, self._unemitted = None, False
        self._apply(self._merge_claims(self.motor.hard_neutral(), self.clock()))
        self.log.append("neutral_sent", claims_kept=sorted(self._claims))  # sent, not observed: no adapter reads back

    def _disarm(self, why: str) -> None:
        had_output = self._owner is not None
        self.policy.revoke()
        if had_output:  # never cut the player's own frames
            self._flush(keep_player=True)
        self.log.append("disarm", reason=why, delegations_revoked=True)

    def _focused(self) -> bool:
        try:
            return bool(self.focus())
        except Exception:
            return False

    def _recheck(self, now: float) -> None:
        """Before every write: the grant behind the queued output and the focus it needs must still hold."""
        if self._owner is None and not self.policy.delegations:
            self._was_focused = False
            return
        focused = self._focused() if self.cfg.require_focus else True
        lost = not focused and (self._owner is not None or self._was_focused)
        self._was_focused = focused
        if lost:
            self._disarm("focus lost")
        elif self._owner is not None:
            d = self.policy.delegations.get(self._owner)
            if d is None or not d.active(now):
                self._disarm("grant ended")

    def counters(self) -> dict:
        """Seven separate counts. None means nothing has reported that kind, not zero."""
        return {
            **self._ai,
            "effect_observed": self._effects,
            "skill_completed": self._skills,
            "interventions": dict(self._interventions),
        }

    def note_effect(self) -> None:
        self._effects = (self._effects or 0) + 1

    def note_skill_completed(self) -> None:
        self._skills = (self._skills or 0) + 1

    def handle_raw(self, key: bytes, raw: bytes) -> None:
        try:
            msg_type, body = verify_message(key, raw)
        except BadSignature as exc:
            self.stats["bad_signature"] += 1
            self.log.append("rejected_message", reason=str(exc))
            return
        try:
            self.handle(msg_type, body)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError) as exc:
            self.stats["malformed"] += 1
            self.log.append("rejected_message", reason=f"malformed {msg_type}: {type(exc).__name__}: {exc}")

    def handle(self, msg_type: str, body: dict) -> bool | None:
        """For an intent, returns whether it was accepted."""
        with self._lock:
            return self._handle(msg_type, body)

    def _handle(self, msg_type: str, body: dict) -> bool | None:
        now = self.clock()
        if msg_type == "intent":
            p = IntentPacket.from_dict(body)
            epoch = self._halt_epoch
            self.stats["proposed"] += 1
            ai = p.source.value != "player"
            self._ai["proposed"] += ai
            focused = self._focused()
            d = self.policy.evaluate(p, now, focused)
            self.log.append(
                "intent",
                allow=d.allow,
                reasons=d.reasons,
                source=p.source.value,
                age_ms=round((now - p.created_at) * 1000.0, 1),
                seq=p.seq,
                producer=p.producer,
                claims=list(p.claims),
                delegation_id=p.delegation_id,
                player_intent_ref=p.player_intent_ref,
                confidence=p.confidence,
                frames=len(p.frames),
                note=p.note,
            )
            if epoch != self._halt_epoch:  # STOP landed during admission
                self.stats["denied"] += 1
                self._ai["denied"] += ai
                self.log.append("intent_cancelled", seq=p.seq, reason="stopped during admission")
                return False
            if d.allow and d.packet is not None and d.packet.claims:
                self.stats["allowed"] += 1
                self._ai["accepted"] += ai
                f = d.packet.frames[-1]
                for c in d.packet.claims:
                    self._claims[c] = (f.buttons if c == "buttons" else getattr(f, c), now)
                return True
            elif d.allow and d.packet is not None:
                self.stats["allowed"] += 1
                self._ai["accepted"] += ai
                self._watchdog_neutral = False
                if d.packet.source.value == "player":
                    self._claims.clear()  # full takeover supersedes partial claims
                    if any(not is_neutral(f, 0.2, 0.2) for f in d.packet.frames):  # drift is not a takeover
                        self.policy.revoke()  # barge-in: the AI needs a fresh grant
                    if self._owner is not None:
                        self._count_intervention("player input")
                        self._taken = True
                    self._owner, self._unemitted = None, False
                else:
                    self._owner, self._unemitted = d.packet.delegation_id, True
                    self._taken = False
                self.motor.schedule(d.packet.frames, d.packet.frame_dt_ms, d.packet.source, now)
                return True
            else:
                self.stats["denied"] += 1
                self._ai["denied"] += ai
                return False
        elif msg_type == "grant":
            dl = Delegation.from_dict(body)
            problems = self.policy.grant(dl)
            self.log.append("grant", delegation=dl.to_dict(), refused=problems)
        elif msg_type == "revoke":
            target = body.get("id")
            self.policy.revoke(target)
            if body.get("cause") and not (self._taken and body["cause"] == "player takeback"):
                self._count_intervention(str(body["cause"]))
            if self._owner is not None and target in (None, self._owner):
                self._flush(keep_player=True)  # the player's own frames are never cut
            self.log.append("revoke", id=body.get("id"))
        elif msg_type == "presence":
            self.policy.note_presence(now)
        elif msg_type == "command":
            # A player instruction (voice, gaze, switch). Logged so later output can cite it.
            self.policy.note_presence(now)
            self.log.append(
                "player_command", **{k: body.get(k) for k in ("id", "verb", "target", "manner", "scope", "text", "via")}
            )
        elif msg_type == "halt":
            self._skip_count = body.get("count") is False
            try:
                self.kill.trip(body.get("reason", "halt message"))
            finally:
                self._skip_count = False
        elif msg_type == "resume":
            self._resume("resume message")
        elif msg_type == "shutdown":
            self.running = False
            self.log.append("shutdown_requested")
        else:
            self.log.append("unknown_message", msg_type=msg_type)

    def _resume(self, how: str) -> None:
        if self.kill.tripped or self.policy.halted:
            self.kill.clear()
            self.policy.resume()
            self.log.append("resume", how=how, note="delegations stay revoked; the player must grant again")

    def tick(self) -> GamepadFrame:
        now = self.clock()
        self.kill.poll_stop_file()
        if self.kill.take_resume_request():
            self._resume("resume hotkey")
        with self._lock:
            if self.policy.halted:
                frame = GamepadFrame.neutral()
                self._apply(frame)
                return frame
            self._recheck(now)
            # A chunk plays out in full, then the Governor eases to neutral once the policy
            # stops talking. The watchdog watches what was actually played, not what arrived: a long chunk keeps
            # playing after its packet, and cutting it at packet age would truncate real movement.
            last = self.motor.last_played
            if (
                last is not None
                and not self._watchdog_neutral
                and not self.motor.pending()
                and (now - last) * 1000.0 > self.cfg.watchdog_ms
            ):
                self.motor.clear()
                self._watchdog_neutral = True
                self.log.append("watchdog", note=f"no output played for {self.cfg.watchdog_ms} ms; easing to neutral")
            frame = self._merge_claims(self.motor.step(now), now)
            if self.policy.halted:  # STOP arrived while this frame was being made
                frame = GamepadFrame.neutral()
            self._apply(frame)
            if self._unemitted and frame != GamepadFrame.neutral():
                self.stats["emitted"] += 1
                self._ai["emitted"] += 1
                self._unemitted = False
        return frame

    def _merge_claims(self, f: GamepadFrame, now: float) -> GamepadFrame:
        ttl = self.cfg.claim_ttl_ms / 1000.0
        live = {c: v for c, (v, t) in self._claims.items() if now - t <= ttl}
        for c in [c for c in self._claims if c not in live]:
            del self._claims[c]
        if not live:
            return f
        vals = {a: live.get(a, getattr(f, a)) for a in ("lx", "ly", "rx", "ry", "lt", "rt")}
        return GamepadFrame(**vals, buttons=live.get("buttons", f.buttons))

    def close(self) -> None:
        """Always leaves the controller neutral, even if the adapter misbehaves."""
        try:
            with self._lock:
                self.adapter.apply(self.motor.hard_neutral())
                self.adapter.close()
        finally:
            self.log.append("session_end", stats=self.stats)
            self.log.close(seal_key=self.seal_key)

    # ------------------------------------------------------------------
    def serve(self, endpoint: str, key: bytes, tick_hz: float = 120.0) -> None:
        """Main loop. endpoint must be a localhost address."""
        import zmq

        if not (endpoint.startswith("tcp://127.0.0.1:") or endpoint.startswith("ipc://")):
            raise ValueError("the Governor only listens on localhost")
        ctx = zmq.Context()
        sock = ctx.socket(zmq.PULL)
        sock.bind(endpoint)
        poller = zmq.Poller()
        poller.register(sock, zmq.POLLIN)
        period = 1.0 / tick_hz
        next_tick = self.clock()
        try:
            while self.running:
                timeout_ms = max(0, int((next_tick - self.clock()) * 1000))
                events = dict(poller.poll(timeout_ms))
                while sock in events:
                    try:
                        raw = sock.recv(flags=zmq.NOBLOCK)
                    except zmq.Again:
                        break
                    self.handle_raw(key, raw)
                if self.clock() >= next_tick:
                    self.tick()
                    next_tick += period
                    if next_tick < self.clock():  # fell behind: do not burst
                        next_tick = self.clock() + period
        finally:
            self.close()
            sock.close(0)
            ctx.term()
