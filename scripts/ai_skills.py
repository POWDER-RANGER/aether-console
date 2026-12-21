"""Deterministic skills: the model picks which one, and the skill picks the moves.

A skeleton. Perception is passed in, and None means unknown: a skill never moves on an unknown. Nothing here can see a
patrol or a pocket yet, so with no senses given every skill holds still and then hands the game back.

A skill's step(picture, world) returns (move, "") while it runs, then (None, outcome). Outcomes: "done", or why not.
"""

from __future__ import annotations

SKILLS = ("wait_for_window", "cross_to_pocket", "hold_and_report")
PATIENCE = 40  # looks, half a second apart, before a wait is given up
PROMPT = (
    "You are choosing what to do next in the game in the last picture. Goal: {goal}\n"
    'Answer only JSON: {{"see": "<what matters on screen, under 12 words>", "progress": "closer|same|worse|unknown", '
    '"move": "<one of: {skills}>"}}. wait_for_window: stay still until the way is clear. cross_to_pocket: go to the '
    "next safe spot once it is clear. hold_and_report: you cannot tell what to do; hand the game back."
)


def _unknown(picture, world):
    return None


class Senses:
    def __init__(self, window_open=_unknown, at_pocket=_unknown):
        """Each is (picture, world) -> True, False, or None for unknown."""
        self.window_open, self.at_pocket = window_open, at_pocket


class WaitForWindow:
    def __init__(self, senses, patience=PATIENCE):
        self.senses, self.left = senses, patience

    def step(self, picture, world):
        seen = self.senses.window_open(picture, world)
        if seen is True:
            return None, "done"
        self.left -= 1
        if self.left < 0:
            return None, "window unknown" if seen is None else "window never opened"
        return "wait", ""


class CrossToPocket:
    def __init__(self, senses, route=()):
        """route: the moves from here to the next pocket, mapped per area."""
        self.senses, self.route, self.walked = senses, list(route), 0

    def step(self, picture, world):
        if not self.route:
            return None, "no route mapped"
        if self.walked == len(self.route):
            there = self.senses.at_pocket(picture, world)
            return None, "done" if there is True else "arrival unknown" if there is None else "missed the pocket"
        if self.senses.window_open(picture, world) is not True:  # closed or unknown: stop where we are
            return None, "window closed or unknown"
        self.walked += 1
        return self.route[self.walked - 1], ""


class HoldAndReport:
    def __init__(self, looks=4):
        self.left = looks

    def step(self, picture, world):
        self.left -= 1
        return ("wait", "") if self.left >= 0 else (None, "holding")


class SkillBook:
    def __init__(self, senses=None, route=()):
        self.senses, self.route = senses or Senses(), route

    def make(self, name):
        """The named skill, or a hold for any name that is not one."""
        if name == "wait_for_window":
            return WaitForWindow(self.senses)
        if name == "cross_to_pocket":
            return CrossToPocket(self.senses, self.route)
        return HoldAndReport()
