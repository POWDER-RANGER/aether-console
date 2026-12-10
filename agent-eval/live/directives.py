"""Typed instructions for the live bot: parse what the player wrote in the console's context box. Pure.

The context box is the control surface. A line is turned into zero or more directives, each with a plain
acknowledgement the console shows, so the player sees what the bot understood. Unrecognised words are never
guessed at: they come back as a note that is logged and shown, and nothing is sent to the game for them.

  sneak | crouch | stealth      move crouched from now on
  run | hurry | stand           stand and run (no crouch) unless a step needs it
  auto                          back to the learned per-step stance (the default)
  wait [N]                      stand and watch for N seconds (default 2, at most 6): patrol timing
  pause | hold                  stop moving until "go" (the player asked for it)
  go | resume | continue        end a pause
  avoid up|down|left|right      treat that lane as watched at this step
  clear                         forget typed avoid lanes
  skip takedown                 leave the sneezing guard alone
  takedown                      try the takedown again if it was skipped
  stop | halt | abort           end the run
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LANES = {"up": "DPAD_UP", "down": "DPAD_DOWN", "left": "DPAD_LEFT", "right": "DPAD_RIGHT", "north": "DPAD_UP",
         "south": "DPAD_DOWN", "west": "DPAD_LEFT", "east": "DPAD_RIGHT"}  # fmt: skip
MAX_WAIT_S = 6.0
DEFAULT_WAIT_S = 2.0
HELP = "sneak, run, auto, wait 2, pause, go, avoid left, clear, skip takedown, stop"


@dataclass(frozen=True)
class Directive:
    kind: str  # stance | wait | pause | resume | avoid | clear | takedown | stop | note
    value: object = None
    ack: str = ""


def parse(text):
    """Directives for one typed line, in the order written."""
    words = re.findall(r"[a-z]+|\d+(?:\.\d+)?", text.lower())
    out: list[Directive] = []
    i = 0
    while i < len(words):
        w = words[i]
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w in ("sneak", "crouch", "stealth", "sneaky", "quiet", "quietly"):
            out.append(Directive("stance", "sneak", "Sneaking: crouched from here on."))
        elif w in ("run", "hurry", "stand", "faster", "sprint"):
            out.append(Directive("stance", "run", "Running: standing, no crouch."))
        elif w == "auto":
            out.append(Directive("stance", "auto", "Stance back to the learned per-step plan."))
        elif w == "wait":
            secs = DEFAULT_WAIT_S
            if re.fullmatch(r"\d+(?:\.\d+)?", nxt):
                secs = min(MAX_WAIT_S, max(0.2, float(nxt)))
                i += 1
            out.append(Directive("wait", secs, f"Waiting {secs:g} s, crouched, then moving on."))
        elif w in ("pause", "hold"):
            out.append(Directive("pause", None, "Paused. Say go to continue."))
        elif w in ("go", "resume", "continue"):
            out.append(Directive("resume", None, "Going."))
        elif w == "avoid" and nxt in LANES:
            out.append(Directive("avoid", LANES[nxt], f"Treating {nxt} as watched here."))
            i += 1
        elif w == "clear":
            out.append(Directive("clear", None, "Typed avoid lanes cleared."))
        elif w == "skip" and nxt == "takedown":
            out.append(Directive("takedown", False, "Leaving the sneezing guard alone."))
            i += 1
        elif w == "takedown":
            out.append(Directive("takedown", True, "Takedown on."))
        elif w in ("stop", "halt", "abort"):
            out.append(Directive("stop", None, "Stopping the run."))
        i += 1
    if not out and text.strip():
        out.append(Directive("note", text.strip(), f"Noted, but no command matched. Try: {HELP}."))
    return out
