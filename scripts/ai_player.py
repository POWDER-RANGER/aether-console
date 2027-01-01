"""The AI player behind the touchpad handoff.

It looks at the game, asks a local model for one move toward the goal, and sends that move to the Governor under a
delegation the player granted. It never touches a controller itself: the Governor decides, and drives the virtual pad.
Taking control back revokes the delegation, so a move the model is still thinking about is thrown away.

Self-check: the next picture is taken only after the last move has finished, and the model gets the picture from
before the move too. The console compares the two itself, and gives control back after STUCK_LIMIT moves in a row
that changed nothing. What the model says about its own progress is advice to itself, never a reason to carry on.

The Governor is only called from the caller's thread (poll); the model runs on a worker thread.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections import deque
from pathlib import Path

import bot_memory
from ai_skills import PROMPT as SKILL_PROMPT
from ai_skills import SKILLS
from PIL import ImageChops, ImageDraw

from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source

# move name -> (controls, how long it is held in seconds)
MOVES = {
    "forward": ({"ly": 1.0}, 0.6),
    "back": ({"ly": -1.0}, 0.6),
    "left": ({"lx": -1.0}, 0.4),
    "right": ({"lx": 1.0}, 0.4),
    "confirm": ({"buttons": frozenset({"SOUTH"})}, 0.15),
    "cancel": ({"buttons": frozenset({"EAST"})}, 0.15),
    "menu_up": ({"buttons": frozenset({"DPAD_UP"})}, 0.15),
    "menu_down": ({"buttons": frozenset({"DPAD_DOWN"})}, 0.15),
    "wait": ({}, 0.0),
    # Longer holds: fewer looks per stretch of floor. One packet holds at most 2.1 s.
    "forward_long": ({"ly": 1.0}, 1.4),
    "left_long": ({"lx": -1.0}, 1.0),
    "right_long": ({"lx": 1.0}, 1.0),
    # Stance: Cargo Dock's pipe needs a crouch and a crawl of about five seconds.
    "crouch": ({"buttons": frozenset({"SOUTH"})}, 0.18),
    "crawl": ({"ly": 1.0}, 2.0),
}
# When the game's config maps movement to the POV hat, the same moves press the D-pad. The stick stays for other games.
WALK_HAT = {
    "forward": "DPAD_UP",
    "forward_long": "DPAD_UP",
    "crawl": "DPAD_UP",
    "back": "DPAD_DOWN",
    "left": "DPAD_LEFT",
    "left_long": "DPAD_LEFT",
    "right": "DPAD_RIGHT",
    "right_long": "DPAD_RIGHT",
}
PROGRESS = ("closer", "same", "worse", "unknown")
FRAME_MS = 1000 / 120
SETTLE_S = 0.3  # after a move, before judging it
WAIT_S = 0.5  # between looks while nothing is to be done
STUCK_LIMIT = 8
LOOP_WINDOW = 8  # moves without getting closer, looked at together
LOOP_TURNS = 3  # reversals inside it that make a loop
LOOP_LIMIT = 3  # loops in a row, each recovered from, before the game is given back
RECOVER_TURNS = 3  # looks the looping moves are not offered for
OPPOSITE = {"left": "right", "right": "left", "forward": "back", "back": "forward"}
CHANGED = 0.012  # fraction of the picture; idle animation measures about 0.005
DEFAULT_GOAL = "Get further in the game."
RADAR_BOX = (0.733, 0.064, 0.952, 0.285)  # where Metal Gear draws it, as fractions of the picture
RADAR_NOTE = (
    "\nThe last picture is the radar, enlarged: a top-down map of where you are now. You are the dot in the middle, "
    "red dots are guards, their cones are what they see, lines are walls. Up on the radar is forward, down is back. "
    "Do not walk into a wall line or a guard's cone."
)
STICK_WORDS = {"DPAD_UP": "forward", "DPAD_DOWN": "back", "DPAD_LEFT": "left", "DPAD_RIGHT": "right"}
PROMPT = (
    "You are playing the game in the last picture with a controller. Goal: {goal}\n"
    'Choose the single next move. Answer only JSON: {{"see": "<what matters on screen, under 12 words>", '
    '"progress": "closer|same|worse|unknown", "move": "<one of: {moves}>"}}. '
    "If the screen asks for a button, or shows a menu or title, press confirm. In a playable scene, move toward the "
    "goal. Choose wait only during cutscenes, loading screens and dialogue. forward_long, left_long and right_long "
    "cover more ground per look: use them when the way is clear. crouch toggles standing and crouching; crawl moves "
    "forward and only gets anywhere while crouched, through a low pipe or vent."
)


def radar(image):
    """The radar cut out and enlarged, or None when it is not on screen (menus, cutscenes, alerts)."""
    width, height = image.size
    left, top, right, bottom = RADAR_BOX
    crop = image.convert("RGB").crop((int(width * left), int(height * top), int(width * right), int(height * bottom)))
    pixels = crop.resize((125, 95)).tobytes()
    green = sum(g > 90 and g - r > 50 for r, g in zip(pixels[0::3], pixels[1::3]))
    return crop.resize((672, 504)) if green >= 0.01 * 125 * 95 else None


# Intel stage names and the stage id the game's memory reports for the same place.
STAGE_IDS = {"cargo-dock": "s00a", "dock": "s00a"}


def guided_route(route, sensed, enabled):
    """The route hint, or "" and the reason it was left out. A hint is used only when asked for and the measured
    stage is the stage that hint describes."""
    if not route:
        return "", "no route notes"
    if not enabled:
        return "", "route guidance is off"
    stage = (sensed or {}).get("stage") if isinstance(sensed, dict) else None
    if isinstance(stage, bytes):
        stage = stage.decode("ascii", "replace")
    stage = str(stage).strip("\x00") if stage else ""
    if not stage:
        return "", "no measured stage"
    wanted = ""
    for name, ident in STAGE_IDS.items():
        if name in route.casefold():
            wanted = ident
            break
    if not wanted or stage != wanted:
        return "", f"measured stage {stage} does not match the route"
    return route, f"measured stage {stage}"


def route_hint(knowledge):
    """The route notes kept beside a game's knowledge file, as words. Reference for the model, never a script."""
    if not knowledge:
        return ""
    for path in sorted(Path(knowledge).parent.glob("*.intel.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            steps = [
                f"{n}. {point['label']} ({STICK_WORDS.get(point.get('action'), 'button')}; {point['landmark']})"
                for n, point in enumerate(data["waypoints"], 1)
            ]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if steps:
            return f"Route notes for {data.get('stage', path.stem)}: " + " ".join(steps)
    return ""


def base(move):
    return str(move).removesuffix("_long")


def reversals(moves):
    """How often one move undoes the one before it: left then right, forward then back."""
    moves = list(moves)
    return sum(OPPOSITE.get(base(a)) == base(b) for a, b in zip(moves, moves[1:]))


def changed(before, after):
    """Did the picture change by more than idle animation? The radar corner moves on its own, so it is left out."""
    small = []
    for image in (before, after):
        thumb = image.convert("L").resize((64, 48))
        ImageDraw.Draw(thumb).rectangle((46, 0, 63, 14), fill=0)
        small.append(thumb)
    pixels = ImageChops.difference(*small).tobytes()
    return sum(value > 12 for value in pixels) / len(pixels) >= CHANGED


def on_a_thread(work, *args):
    threading.Thread(target=work, args=args, daemon=True).start()


class AIPlayer:
    def __init__(self, gov, observe, decide, goal=DEFAULT_GOAL, clock=time.monotonic, spawn=on_a_thread):
        """decide(pictures, prompt, moves) -> {"move", "progress", "see"}; pictures are oldest first. A practice run
        passes its own clock and spawn, so that a game can run faster than real time."""
        self.clock, self.spawn = clock, spawn
        self.gov, self.observe, self.decide, self.goal = gov, observe, decide, goal
        self.route = ""
        self.advise = None  # picture -> what recorded play did at a moment like it
        self.journal = None  # a run_log.RunLog, when the run is being kept
        self.human: deque = deque(maxlen=12)  # what the player did after taking over
        self.human_state, self.frame_id = None, 0
        self.sensed = None
        self.skills = None  # a ai_skills.SkillBook: the model then picks skills, never moves (off by default)
        self.saw_radar = False
        self.has_radar = False  # only a game whose radar sits at RADAR_BOX; the console says which
        self.facts = None  # returns a line of the game's own live data, or ""
        self.live = ""  # that line, as it went with the last question
        self.memory = None  # a bot_memory.Memory, when what this player learns is being kept
        self.cancel = None  # tells a slow brain to drop what it is working on; called when a grant ends or starts
        self.buttons = {}  # move -> pad button, where this game wants another one than MOVES
        self.walk = "stick"  # "hat" when this game reads movement from the D-pad / POV
        self.route_on = False  # scripted route notes stay off unless the setting asks for them
        self.route_note = ""  # why the last route hint was used or left out
        self.effect = ""  # whether the last judged move changed the picture
        self.notes = ""  # the advice and lessons that went with the last question
        self.delegation = None
        self.turn = self.seq = self.moves_made = 0
        self.session = uuid.uuid4().hex[:8]  # grant ids are never reused, across restarts too
        self.thinking = False
        self.answer = None  # (turn, picture, reply, error)
        self.last_move = self.error = self.see = self.progress = ""
        self._reset()

    def _reset(self):
        self.history: deque = deque(maxlen=6)  # [move, "changed the screen" | "changed nothing", progress]
        self.before = None  # the picture the last move was chosen from
        self.still = 0
        self.pending = None  # (picture, move, screen changed) of the last move, until its progress is known
        self.recent: deque = deque(maxlen=LOOP_WINDOW)  # moves since the model last said it was closer
        self.loops, self.ban, self.banned = 0, 0, frozenset()
        self.ready_at = 0.0
        self.skill = None  # (name, the running skill)

    @property
    def playing(self):
        return self.delegation is not None

    def start(self, seconds=600):
        self.turn += 1
        if self.cancel:
            self.cancel()  # nothing from before this grant may still be worked on
        now = self.clock()
        self.delegation = Delegation(
            f"touchpad-{self.session}-{self.turn}", "full_autopilot", now, now + seconds, "touchpad handoff"
        )
        self.gov.handle("resume", {})
        self.gov.handle("grant", self.delegation.to_dict())
        self.error = self.last_move = self.see = self.progress = ""
        self._reset()

    def learn(self, progress):
        """Keep the last move with what came of it. progress is what the model said when it next looked."""
        if self.pending and self.memory:
            picture, move, moved = self.pending
            self.memory.record(picture, move, bot_memory.outcome(moved, progress))
        self.pending = None

    def stop(self, took_back=None):
        """took_back: whether a person ended it; guessed from the state when the caller does not say."""
        self.learn("unknown")
        if self.delegation:
            if took_back is None:
                took_back = not self.error and self.delegation.active(self.clock())
            self.gov.handle("revoke", {"id": self.delegation.id, "cause": "player takeback" if took_back else ""})
            if self.journal:
                self.journal.write("end", reason=self.error or "taken back or expired", moves=self.moves_made)
            self.delegation, self.answer, self.skill = None, None, None
            self.turn += 1  # an answer still on its way belongs to an old turn
            if self.cancel:
                self.cancel()

    def observe_player(self, pad, cause):
        """While the player drives: keep each change in their input. Sends nothing."""
        buttons = sorted(pad.buttons)
        sticks = [round(v * 2) / 2 if abs(v) >= 0.35 else 0.0 for v in (pad.lx, pad.ly, pad.rx, pad.ry)]  # drift
        state = (buttons, sticks, pad.lt > 0.3, pad.rt > 0.3)
        if state == self.human_state:
            return
        self.human_state = state
        self.frame_id += 1
        names = buttons + [f"{n} {v:+g}" for n, v in zip(("lx", "ly", "rx", "ry"), sticks) if v]
        if names:
            self.human.append(" ".join(names))
        if self.journal:
            try:  # the screen the input was answering; a training row needs it
                picture = self.observe()
            except Exception:
                picture = None
            self.journal.write(
                "human_edge",
                picture,
                frame_id=self.frame_id,
                cause=cause,
                buttons=buttons,
                sticks=sticks,
                triggers=[pad.lt, pad.rt],
            )

    def forget_player(self):
        """A different game, or no game: what the player did no longer applies."""
        self.human.clear()
        self.human_state, self.frame_id = None, 0

    def poll(self):
        """Call often. Sends a finished move; once it has played out, checks it and starts on the next."""
        if not self.playing:
            return
        now = self.clock()
        if not self.delegation.active(now):
            self.stop()
            return
        if self.answer:
            turn, picture, reply, error = self.answer
            self.answer = None
            if turn == self.turn:
                if error:  # no model, no moves: give the game back instead of guessing
                    self.error = error
                    self.stop()
                    return
                self.before = picture
                self.see = str(reply.get("see", ""))[:80]
                self.progress = reply.get("progress") if reply.get("progress") in PROGRESS else "unknown"
                self.learn(self.progress)
                if self.progress == "closer":
                    self.loops, self.ban = 0, 0
                    self.recent.clear()
                if self.skills:
                    name = reply.get("move") if reply.get("move") in SKILLS else "hold_and_report"
                    self.skill = (name, self.skills.make(name))
                    if self.journal:
                        self.journal.write("skill", picture, name=name, see=self.see, progress=self.progress)
                    return
                seconds = self.send(reply.get("move"))
                if seconds is None:
                    self.error = "the Governor refused the move"
                    self.stop()
                    return
                if self.journal:
                    self.journal.write(
                        "step",
                        picture,
                        world=self.sensed,
                        intent=self.last_move,
                        held_s=seconds,
                        see=self.see,
                        progress=self.progress,
                        radar=self.saw_radar,
                    )
                self.ready_at = now + (seconds + SETTLE_S if seconds else WAIT_S)
        if self.playing_out():  # the motor model starts a move up to 0.4 s late, so its length alone says too little
            self.ready_at = max(self.ready_at, now + SETTLE_S)
        if self.thinking or self.answer or now < self.ready_at:
            return
        if self.skill:
            self._run_skill(now)
            return
        picture = self.observe()
        self.sensed = self.journal.sense() if self.journal else None
        pictures = [picture]
        if self.before is not None:
            moved, acted = changed(self.before, picture), self.last_move != "wait"
            if self.journal:
                self.journal.write("delta", intent=self.last_move, screen_changed=moved, world_after=self.sensed)
            if moved:
                self.still = 0
                if acted and hasattr(self.gov, "note_effect"):
                    self.gov.note_effect()
            elif acted or self.still:  # once moves are failing, waiting does not get the console out of it
                self.still += 1
            if acted:
                effect = "changed the screen" if moved else "changed nothing"
                self.effect = effect
                self.history.append([self.last_move, effect, self.progress])
                pictures = [self.before, picture]
                self.pending = (self.before, self.last_move, moved)
                self.recent.append(self.last_move)
                if len(self.recent) == LOOP_WINDOW and reversals(self.recent) >= LOOP_TURNS:
                    self.loops += 1
                    self.banned = frozenset(base(move) for move in list(self.recent)[-4:])
                    self.ban = RECOVER_TURNS
                    self.recent.clear()
                    if self.journal:
                        self.journal.write("loop", loops=self.loops, banned=sorted(self.banned))
                    if self.loops >= LOOP_LIMIT:
                        self.error = f"looping: {self.loops} times back and forth without getting closer"
                        self.stop()
                        return
            if self.still >= STUCK_LIMIT:
                self.error = f"stuck: {STUCK_LIMIT} moves in a row changed nothing"
                self.stop()
                return
        prompt, scope = self.prompt(), radar(picture) if self.has_radar else None
        advice = self.advise(picture) if self.advise else ""
        if advice:
            prompt += "\n" + advice
        lessons = self.memory.advise(picture) if self.memory else ""
        if lessons:
            prompt += "\n" + lessons
        self.notes = "\n".join(text for text in (advice, lessons) if text)
        if self.skills:
            prompt = SKILL_PROMPT.format(goal=self.goal, skills=", ".join(SKILLS))
        self.saw_radar = scope is not None
        if self.saw_radar:
            pictures, prompt = [*pictures, scope], prompt + RADAR_NOTE
        self.thinking = True
        moves = self.allowed()
        if self.ban:
            self.ban -= 1
            if not self.ban:
                self.banned = frozenset()
        self.spawn(self._think, self.turn, picture, pictures, prompt, SKILLS if self.skills else moves)

    def playing_out(self):
        motor = getattr(self.gov, "motor", None)
        return bool(motor and motor.pending())

    def _run_skill(self, now):
        """One step of the chosen skill. Its moves go through the Governor like any other."""
        name, skill = self.skill
        picture = self.observe()
        self.sensed = self.journal.sense() if self.journal else None
        move, outcome = skill.step(picture, self.sensed)
        if outcome:
            self.skill = None
            self.before, self.still = None, 0  # holding still on purpose is not being stuck
            self.history.append([name, outcome, self.progress])
            if self.journal:
                self.journal.write("skill_end", picture, name=name, outcome=outcome, world=self.sensed)
            if name == "hold_and_report" or outcome != "done":  # hand back rather than guess
                self.error = f"{name}: {outcome}"
                self.stop()
            return
        seconds = self.send(move)
        if seconds is None:
            self.error = "the Governor refused the move"
            self.stop()
            return
        if self.journal:
            self.journal.write("step", picture, world=self.sensed, intent=self.last_move, held_s=seconds, skill=name)
        self.ready_at = now + (seconds + SETTLE_S if seconds else WAIT_S)

    def allowed(self):
        """What has just changed nothing is not offered again straight away, long or short: a wall stops both."""
        failed = base(self.history[-1][0]) if self.still else None
        return [move for move in MOVES if base(move) != failed and not (self.ban and base(move) in self.banned)]

    def prompt(self):
        text = PROMPT.format(goal=self.goal, moves=", ".join(MOVES))
        self.live = self.facts() if self.facts else ""  # the game's own live data, where it offers any
        if self.live:
            text += f"\n{self.live}"
        hint, self.route_note = guided_route(self.route, self.sensed, self.route_on)
        if hint:
            text += f"\n{hint}\nWork out from the picture and radar which step you are at and head for the next."
        if not self.history:
            if self.human:
                text += f"\nThe player took over and has now given the game back. Their inputs, oldest first: {'; '.join(self.human)}."
            return text
        if self.ban:
            text += (
                f" You have been going back and forth without getting closer: do not use {', '.join(sorted(self.banned))} "
                "for now. Try another direction or action."
            )
        tried = "; ".join(f"{move} {effect}" for move, effect, _ in self.history)
        text += f"\nPicture 1 is before your last move and picture 2 is now. Your moves, oldest first: {tried}."
        if self.still:
            text += f" Your last move, {self.history[-1][0]}, changed nothing: choose a different one."
        elif len(self.history) == self.history.maxlen and all(entry[2] != "closer" for entry in self.history):
            text += " You have not got closer lately: try another direction."
        return text

    def _think(self, turn, picture, pictures, prompt, moves):
        try:
            self.answer = (turn, picture, self.decide(pictures, prompt, moves), "")
        except (OSError, ValueError, KeyError) as err:
            self.answer = (turn, picture, {}, str(err))
        finally:
            self.thinking = False

    def send(self, move):
        """Submit one move to the Governor and return how long it is held."""
        self.last_move = move if move in MOVES else "wait"
        controls, seconds = MOVES[self.last_move]
        if self.walk == "hat" and self.last_move in WALK_HAT:
            controls = {"buttons": frozenset({WALK_HAT[self.last_move]})}
        if self.last_move in self.buttons:
            controls = {"buttons": frozenset({self.buttons[self.last_move]})}
        if not seconds:
            self.moves_made += 1
            return 0.0
        self.seq += 1
        frames = (GamepadFrame(**controls),) * max(1, round(seconds * 1000 / FRAME_MS))
        frames += (GamepadFrame.neutral(),)  # let go; without it the Governor holds on until its watchdog, 0.5 s more
        packet = IntentPacket(seq=self.seq, source=Source.REFLEX, created_at=self.clock(), ttl_ms=500,
                              frames=frames, frame_dt_ms=FRAME_MS, producer="aether-ai-player",
                              delegation_id=self.delegation.id, note=self.last_move)  # fmt: skip
        if self.gov.handle("intent", packet.to_dict()) is False:
            return None  # refused: not a move, and nothing to check afterwards
        self.moves_made += 1
        self.human.clear()
        return seconds
