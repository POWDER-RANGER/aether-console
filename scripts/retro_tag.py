"""Tag team: the player and the AI player share one pad and swap it every 20 to 30 seconds. No drawing, no SDL.

Switching tag team on is what lets the AI take its turns. Each turn is a new grant that ends with the turn. The player
can take the pad in the middle of the AI's turn with any playing button. STOP, another window in front, a hidden game
or an AI player that gives up ends the whole tag team, and only the player can switch it on again.
"""

from __future__ import annotations

import math
import random

from retro_machine import FPS

SHORTEST, LONGEST = 20.0, 30.0  # seconds; the player cannot know when exactly the swap comes until the countdown
COUNTDOWN = 3


class TagTeam:
    def __init__(self, machine, pilot, seed=None):
        self.machine, self.pilot, self.rng = machine, pilot, random.Random(seed)
        goal = machine.game.get("goal") or {}
        self.points_at = int(goal["points"], 16) if goal.get("points") else None
        self.points_name = goal.get("points_name", "points")
        self.on = False
        self.turn, self.left, self.waiting, self.playable = "player", 0.0, False, False
        self.points, self.best, self.swaps = {"player": 0, "ai": 0}, 0, 0
        self.cues: list[str] = []  # "count", "player" or "ai": the window turns them into a sound and a rumble
        self.message = ""

    @property
    def available(self) -> bool:
        return bool(self.pilot and self.pilot.available)

    def start(self) -> None:
        if not self.available:
            raise ValueError("no AI player for this game yet")
        self.pilot.stop("Tag team starts", by_player=False)
        self.on, self.swaps, self.points = True, 0, {"player": 0, "ai": 0}
        self.best = self._points()
        self._begin("player", "Tag team is on. You go first.")

    def stop(self, reason: str, why="Tag team is off. You have control.", by_player=True) -> None:
        if not self.on:
            return
        self.pilot.stop(reason, by_player=by_player)
        self.on, self.waiting, self.message = False, False, why
        self.cues.clear()

    def _begin(self, who: str, message: str) -> None:
        self.turn, self.left, self.message = who, self.rng.uniform(SHORTEST, LONGEST), message
        self.waiting = who == "ai"  # its grant starts when the player's fingers are off the buttons
        self.cues.append(who)

    def step(self, busy: bool) -> None:
        """Once for each display frame, before the game moves. busy: the player is pressing a playing button."""
        if not self.on:
            return
        if not self.pilot.focus():
            self.stop("The game lost focus", "Tag team stopped: another window came in front.", by_player=False)
            return
        if busy and self.pilot.playing:
            self.pilot.stop("You took control: your input.")
            self.swaps += 1
            self._begin("player", "You grabbed the pad.")
        self.playable = self.pilot.ready()
        if not self.playable:  # a menu, or the next level is being built: the clock stands still
            self.pilot.stop("Between levels", by_player=False)
            self.waiting, self.best = self.turn == "ai", 0
            return
        if self.waiting:
            if busy:
                return
            self.pilot.start(seconds=self.left + 5)
            self.waiting = False
        elif self.turn == "ai" and not self.pilot.playing:
            why = self.pilot.why or "The AI player stopped."
            self.stop("The AI player stopped", f"{why} Tag team is off.", by_player=False)
            return
        before, self.left = math.ceil(self.left), self.left - 1 / FPS
        if self.left <= 0:
            self.swaps += 1
            if self.turn == "ai":
                self.pilot.stop("Tag: the player's turn", by_player=False)
                self._begin("player", "Your turn.")
            else:
                self._begin("ai", "The AI player's turn. Any button grabs the pad.")
        elif math.ceil(self.left) < before <= COUNTDOWN + 1:
            self.cues.append("count")

    def _points(self) -> int:
        return self.machine.memory[self.points_at] if self.points_at else 0

    def count(self, driver: str) -> None:
        """After the game moved: whoever held the pad gets the new points. Rewinding does not earn them twice."""
        if self.on and self.playable and self.points_at:
            now = self._points()
            if now > self.best:
                self.points[driver] += now - self.best
                self.best = now

    def banner(self) -> str | None:
        if not self.on:
            return None
        if not self.playable:
            return "Tag team: clock waits for the game"
        if self.waiting:
            return "Let go: it's the AI's turn"
        left = math.ceil(self.left)
        if self.turn == "ai":
            return f"Your turn in {left}" if left <= COUNTDOWN else f"AI's turn: {left}"
        return f"Hand over in {left}" if left <= COUNTDOWN else f"YOUR TURN: {left}"

    def news(self) -> str:
        """What happened since the last look, once, so that it does not talk over the panel's other messages."""
        news, self.message = self.message, ""
        return news

    def tally(self) -> str:
        return f"{self.points_name.capitalize()}: you {self.points['player']}, AI {self.points['ai']}"
