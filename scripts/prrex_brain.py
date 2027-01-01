"""PR-REX as the AI player's brain: the console's own companion in the same socket the foreign brain used.

Where cradle_brain runs an outside planner in a child process and pipes one move back at a time, PR-REX is
native: it lives in this tree (src/prrex), runs in-process, and answers AIPlayer's decide() with the same
contract - pictures and the offered moves in, one validated move name out. It has no way to send a move
itself: AIPlayer checks the answer and hands it to the Governor, so the player grant, focus, STOP, takeback
and the stuck and loop checks stay exactly the ones the built-in brain plays under.

Two speeds, one voice:
  fast        the console's built-in brain (llama_server) answers frame by frame, as today. When a plan
              exists its subgoal is appended to the prompt, so the reflex works toward it.
  deliberate  a supervisor (prrex.supervisor.deliberation.Deliberator) holds the player's goal as a stack
              of subgoals, each optionally carrying a short plan of moves. Planned moves are served one
              per look; after every served move the Deliberator reflects - did the screen change, did
              the subgoal finish - and asks for a new plan when the world disagrees. Deliberation runs on
              its own thread and never blocks a look; while it thinks, the fast layer plays.

The supervisor is the same local model server the built-in brain uses (resolved exactly as Cradle resolves
it, through cradle_brain.find_models), asked planner questions instead of reflex questions.
AETHER_PRREX_SUPERVISOR=ollama plans through the Ollama supervisor in src/prrex instead;
AETHER_PRREX_MODEL picks the model by name. If no supervisor can be reached, PR-REX plays on its fast
layer alone and says so in the log - it never invents a plan.

Ears: the console's audio guard (scripts/audio_guard.py) watches the sound endpoints - when a controller
that is also a sound card takes the default output or microphone, the guard hands it back and records an
event. Those events are drained into the planner's world text as audio cues. That is all the hearing that
exists today: the guard hears endpoint custody, not game sound, and this module does not pretend
otherwise.

Learning: when a grant ends, the newest finished runs under %LOCALAPPDATA%/AetherGameCompanion/runs are
distilled (prrex.supervisor.lessons) into bot_memory records and a lesson store beside it, and the next
grant loads the recent lessons before its first move.

Directive and hints (foundations, not finished features): directive(text) lets the player hand the
planner a goal in their own words, typed today - the seed of the spoken-directive layer. hints() returns
structured hints (what, why, confidence) drawn only from what the companion has actually observed - the
seed of the coaching layer. Nothing here speaks or displays; the console may.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import ai_player  # noqa: E402
import cradle_brain  # noqa: E402

from prrex.supervisor import lessons as lesson_mod  # noqa: E402
from prrex.supervisor.deliberation import Deliberator, Percept  # noqa: E402

STAGES = {
    "starting": "STARTING",
    "gather": "LOOKING",
    "reflect": "CHECKING THE LAST MOVE",
    "infer": "DECIDING WHAT IS NEXT",
    "plan": "FOLLOWING THE PLAN",
}
WORDS = cradle_brain.WORDS  # the move descriptions are the console's own, shared with the other brain


def places():
    """PR-REX is code in this tree, not an install: available when its package imports."""
    try:
        import prrex.backends.llama_supervisor  # noqa: F401
        import prrex.supervisor.deliberation  # noqa: F401
    except ImportError as err:
        raise FileNotFoundError(f"PR-REX is not in this tree: {err}") from err
    return True


def _cue_text(kind, fields):
    """One audio guard event in plain words, saying only what the guard actually reported."""
    fields = fields or {}
    if kind == "audio_returned":
        return (
            f"the {fields.get('side', '?')} sound default was taken by "
            f"{fields.get('taken_by', 'a device')} and given back to {fields.get('returned_to', 'the player')}"
        )
    if kind == "audio_guard_error":
        return f"the audio guard hit an error: {fields.get('error', 'unknown')}"
    return f"{kind}: {fields}"


class AudioCues:
    """Drains an AudioWatch-style event deque into plain-language cues for the planner.

    The provider is the console's AudioWatch (its .events deque), a callable returning the
    events, or any object with an .events deque. Events are (kind, fields) pairs. If the
    deque has rotated past what was seen (it keeps only the newest 50), everything still
    in it is treated as new - an approximation, stated here rather than hidden.
    """

    def __init__(self, provider):
        self.provider = provider
        self._seen = 0

    def _events(self):
        if self.provider is None:
            return []
        if callable(self.provider):
            return list(self.provider() or [])
        events = getattr(self.provider, "events", None)
        return list(events) if events is not None else []

    def drain(self):
        events = self._events()
        fresh = events[self._seen :] if len(events) >= self._seen else events
        self._seen = len(events)
        return [_cue_text(kind, fields) for kind, fields in fresh]


class PrrexBrain:
    def __init__(
        self,
        facts,
        built_in=None,
        log=None,
        supervisor=None,
        memory=None,
        lessons=None,
        runs_root=None,
        audio=None,
        wait_s=20.0,
        assess_gap_s=4.0,
    ):
        """facts() -> goal, route, notes, player, effect, radar_note: what AIPlayer knows beside the picture.

        supervisor, memory, lessons, runs_root and audio are injectable for testing; the console
        leaves them default and sets built_in and memory the way it does for the other brain.
        """
        self.facts, self.built_in = facts, built_in
        self.log = log or (lambda *_args, **_fields: None)
        self.memory = memory  # a bot_memory.Memory, set by the console per game
        self.stage = ""
        self.stopped = False
        self.fresh = True
        self.grants = 0
        self.wait_s = wait_s
        self._gen = 0  # bumped at every grant end: deliberation from an old grant is discarded
        self._lock = threading.RLock()
        self.deliberator = Deliberator(
            backend=supervisor, known_moves=set(ai_player.MOVES), min_assess_gap_s=assess_gap_s
        )
        self._supervisor_injected = supervisor is not None
        self._supervisor_failed = False  # per grant: a dead supervisor is not retried every look
        self._lessons = lessons  # a lessons.LessonStore; default resolved on first use
        self._runs_root = Path(runs_root) if runs_root else lesson_mod.runs_root()
        self._audio = audio if isinstance(audio, AudioCues) else AudioCues(audio)
        self._audio_inbox: deque = deque(maxlen=50)  # events handed in via note_audio()
        self._loaded_lessons: list = []
        self._last_see = ""
        self._directive = ""
        self._delib_thread: threading.Thread | None = None
        self._distill_thread: threading.Thread | None = None

    # -- ears, fed by whoever owns the guard -------------------------------------

    def note_audio(self, kind, fields=None):
        """Take one audio guard event from whoever pops the guard's deque.

        The console's own report loop pops AudioWatch.events for its log and
        status line; it hands each event here as well, so the planner hears
        the same events without two readers fighting over the deque. A
        standalone embedder can instead pass the watch itself as `audio`.
        """
        self._audio_inbox.append((kind, fields or {}))

    def _drain_audio(self):
        cues = self._audio.drain()
        while self._audio_inbox:
            kind, fields = self._audio_inbox.popleft()
            cues.append(_cue_text(kind, fields))
        return cues

    # -- the player's word (foundation for spoken directives) -------------------

    def directive(self, text):
        """Hand the planner a goal in the player's own words. Empty text clears it.

        Typed today; this is the seam the voice layer will call. The directive wins
        over the console's goal field until it is cleared.
        """
        with self._lock:
            self._directive = (text or "").strip()

    def hints(self):
        """Structured hints from what the companion has actually observed. Foundation only:
        the console may display or speak these; nothing here claims a coaching feature."""
        out = list(self.deliberator.hints())
        for lesson in self._loaded_lessons:
            out.append(
                {
                    "kind": "lesson",
                    "text": lesson,
                    "why": "Distilled from an earlier recorded run.",
                    "confidence": 0.6,
                    "t": 0.0,
                }
            )
        return out[::-1][:10]

    # -- supervisor resolution ---------------------------------------------------

    def _ensure_supervisor(self):
        if self.deliberator.backend is not None or self._supervisor_failed:
            return self.deliberator.backend is not None
        mode = os.environ.get("AETHER_PRREX_SUPERVISOR", "llama").lower()
        try:
            if mode == "ollama":
                from prrex.backends.ollama_vlm import OllamaSupervisor

                backend = OllamaSupervisor(model=os.environ.get("AETHER_PRREX_MODEL") or "qwen2.5vl:7b")
                backend.check_model()
            else:
                from prrex.backends.llama_supervisor import LlamaSupervisor

                chat, _embed = cradle_brain.find_models(self.built_in)
                backend = LlamaSupervisor(
                    chat["url"],
                    key=chat["key"],
                    model=os.environ.get("AETHER_PRREX_MODEL") or chat["model"],
                    moves=WORDS,
                )
                backend.check()
        except (OSError, ValueError) as err:
            self._supervisor_failed = True
            self.log("prrex_supervisor", state="unavailable", mode=mode, error=str(err)[:160])
            return False
        self.deliberator.backend = backend
        self.log("prrex_supervisor", state="ready", mode=mode, backend=getattr(backend, "name", type(backend).__name__))
        return True

    def _kick_deliberation(self, percept):
        if self._delib_thread is not None and self._delib_thread.is_alive():
            return
        gen = self._gen

        def run():
            # Resolution can take a while (it may start the console's own server);
            # it happens here, on this thread, never inside a look.
            if not self._ensure_supervisor():
                return
            try:
                self.deliberator.deliberate(percept, still_valid=lambda: self._gen == gen and not self.stopped)
            except OSError as err:
                self.log("prrex_supervisor", state="error", error=str(err)[:160])

        self.stage = "infer"
        self._delib_thread = threading.Thread(target=run, daemon=True)
        self._delib_thread.start()

    # -- learning write-back --------------------------------------------------------

    def _lesson_store(self):
        if self._lessons is None:
            self._lessons = lesson_mod.LessonStore()
        return self._lessons

    def _kick_distillation(self):
        if self._distill_thread is not None and self._distill_thread.is_alive():
            return
        self._distill_thread = threading.Thread(target=self._distill, daemon=True)
        self._distill_thread.start()

    def _distill(self):
        """Fold every finished, undistilled run into memory records and the lesson store."""
        try:
            store = self._lesson_store()
            folders = []
            if self._runs_root.is_dir():
                folders = [d for d in self._runs_root.iterdir() if d.is_dir() and (d / "steps.jsonl").is_file()]
            for folder in sorted(folders, key=lambda d: d.name, reverse=True)[:10]:
                if store.has(folder.name):
                    continue
                rows = lesson_mod.read_steps(folder)
                if not any(row.get("kind") == "end" for row in rows):
                    continue  # still running, or died before it could be judged
                records, summary = lesson_mod.distill_rows(rows)
                if self.memory is not None:
                    from PIL import Image

                    for record in records:
                        try:
                            with Image.open(folder / record["screen"]) as image:
                                self.memory.record(image.copy(), record["move"], record["outcome"])
                        except OSError:
                            continue  # a missing screen teaches nothing; the lesson still lands
                lesson = store.add(folder.name, summary)
                self.log("prrex_lesson", run=folder.name, records=len(records), lesson=lesson)
        except Exception as err:  # distillation must never take the brain down with it
            self.log("prrex_distill", error=f"{err!r}"[:160])

    def _load_lessons(self):
        try:
            self._loaded_lessons = self._lesson_store().recent(3)
        except Exception:
            self._loaded_lessons = []

    # -- what AIPlayer calls ---------------------------------------------------------

    def decide(self, pictures, prompt, moves):
        """AIPlayer's question, on its worker thread: one validated move name back."""
        try:
            return self._decide(pictures, prompt, moves)
        except (OSError, ValueError):
            raise
        except (
            Exception
        ) as err:  # AIPlayer hands the game back on an OSError; anything else it would ask again for ever
            raise OSError(f"PR-REX failed: {err!r}"[:200]) from err

    def _decide(self, pictures, prompt, moves):
        if self.stopped:
            raise OSError("PR-REX was turned off")
        gen = self._gen
        facts = self.facts()
        radar = facts.pop("radar_note", "")
        if radar:
            now_img = pictures[-2] if len(pictures) > 1 else pictures[-1]
            scope = pictures[-1]
            before = pictures[-3] if len(pictures) > 2 else None
        else:
            now_img, scope = pictures[-1], None
            before = pictures[-2] if len(pictures) > 1 else None
        changed = ai_player.changed(before, now_img) if before is not None else None
        goal = self._directive or str(facts.get("goal") or "")
        advice = ""
        if self.memory is not None:
            try:
                advice = self.memory.advise(now_img) or ""
            except Exception:
                advice = ""
        percept = None
        with self._lock, self.deliberator._lock:
            if self.fresh:
                self.fresh = False
                self._supervisor_failed = False
                self._load_lessons()
                backend = self.deliberator.backend
                self.log(
                    "prrex_ready",
                    fast=self.built_in is not None,
                    supervisor=("pending" if backend is None else getattr(backend, "name", type(backend).__name__)),
                    lessons=len(self._loaded_lessons),
                )
            self.deliberator.note_goal(goal)
            percept = Percept(
                image=now_img,
                before=before,
                radar=scope,
                screen_changed=changed,
                see=self._last_see,
                notes=str(facts.get("notes") or ""),
                route=str(facts.get("route") or ""),
                player=str(facts.get("player") or ""),
                audio=self._drain_audio(),
                memory_advice=advice,
                lessons=list(self._loaded_lessons),
            )
            verdict = self.deliberator.observe(percept)
            move = self.deliberator.next_move(moves)
            if move is not None:
                self.deliberator.note_served(move)
                self.stage = "plan"
                progress = "closer" if verdict["subgoal_done"] else "same" if verdict["failed"] else "unknown"
                active = self.deliberator.active_subgoal()
                see = self._last_see or (f"plan: {active.text}" if active else "")
                self.log("prrex_step", move=move, source="plan")
                return {"move": move, "progress": progress, "see": see[:80]}
            want = self.deliberator.want_plan()
        if want:
            self._kick_deliberation(percept)
        if self.built_in is not None:
            reply = self.built_in.decide(pictures, prompt + self._plan_context(), moves)
            if reply.get("move") not in moves:
                raise ValueError(
                    f"the built-in brain answered with a move that was not on offer: {str(reply.get('move'))[:40]}"
                )
            with self._lock, self.deliberator._lock:
                self.deliberator.note_served(reply["move"])
                self._last_see = str(reply.get("see", ""))[:80]
            self.stage = "gather"
            self.log("prrex_step", move=reply["move"], source="fast")
            return reply
        # No plan yet and no fast layer: wait a bounded while for the supervisor, then hand back.
        deadline = time.monotonic() + self.wait_s
        while time.monotonic() < deadline:
            if self.stopped or self._gen != gen:
                raise OSError("dropped: the AI no longer has control")
            with self._lock, self.deliberator._lock:
                move = self.deliberator.next_move(moves)
                if move is not None:
                    self.deliberator.note_served(move)
                    self.stage = "plan"
                    self.log("prrex_step", move=move, source="plan")
                    return {"move": move, "progress": "unknown", "see": ""}
            time.sleep(0.05)
        raise OSError("PR-REX has no plan and no built-in brain to ask")

    def _plan_context(self):
        """What the fast layer is told about the slow layer's intent, appended to its prompt."""
        active = self.deliberator.active_subgoal()
        parts = []
        if self._directive:
            parts.append(f"\nThe player directs: {self._directive}")
        if active is not None:
            parts.append(f"\nCurrent subgoal: {active.text}")
        for lesson in self._loaded_lessons:
            parts.append(f"\nLesson from an earlier run: {lesson}")
        return "".join(parts)

    def cancel(self):
        """The grant ended: drop the plan and any deliberation in flight; distill the finished run."""
        with self._lock, self.deliberator._lock:
            self._gen += 1
            self.grants += 1
            self.fresh = True
            self.stage = ""
            self.deliberator.reset()
        self._kick_distillation()

    def stop(self):
        self.stopped = True
        with self._lock, self.deliberator._lock:
            self._gen += 1
            self.deliberator.reset()
        self._kick_distillation()
