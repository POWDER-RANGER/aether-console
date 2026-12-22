"""The virtual controller the AI uses in a game: which kind, and which of its buttons does what there.

A profile may carry an `ai_pad` section. Without one the AI has an Xbox 360 pad and its moves press the usual buttons.
Nothing here sends input: the console hands the pad to the AI's Governor, which alone moves it.
"""

import re
import struct
from dataclasses import dataclass

from aether.control.intent import BUTTONS

KINDS = ("x360", "ds4")
MOVES_WITH_A_BUTTON = ("confirm", "cancel", "crouch")


@dataclass(frozen=True)
class AiPad:
    kind: str = "x360"
    buttons: tuple[tuple[str, str], ...] = ()  # (move, button) where the game differs from ai_player.MOVES
    one_controller: bool = False  # the game listens only to the first controller it finds when it starts


DEFAULT = AiPad()


def of(card):
    return card.ai_pad if card else DEFAULT


def from_profile(section):
    """Raises ValueError with words for the player when the section is wrong."""
    if section is None:
        return DEFAULT
    if not isinstance(section, dict) or set(section) - {"kind", "buttons", "one_controller"}:
        raise ValueError("'ai_pad' may only hold kind, buttons and one_controller")
    kind, buttons = section.get("kind", "x360"), section.get("buttons", {})
    one = section.get("one_controller", False)
    if kind not in KINDS:
        raise ValueError(f"'ai_pad' kind must be one of {', '.join(KINDS)}")
    if not isinstance(one, bool):
        raise ValueError("'ai_pad' one_controller must be true or false")
    if not isinstance(buttons, dict) or any(
        move not in MOVES_WITH_A_BUTTON or button not in BUTTONS for move, button in buttons.items()
    ):
        raise ValueError(f"'ai_pad' buttons must name {', '.join(MOVES_WITH_A_BUTTON)} and a controller button each")
    return AiPad(kind, tuple(sorted(buttons.items())), one)


# -- what the game's own files say, for scripts/check_ai_pad.py. Read only. --------------------------------------------

IDS = {"x360": "028E045E", "ds4": "05C4054C"}
# The order in which Windows numbers each pad's buttons for DirectInput.
RAW = {
    "x360": ("SOUTH", "EAST", "WEST", "NORTH", "LEFT_SHOULDER", "RIGHT_SHOULDER", "BACK", "START", "LEFT_THUMB",
             "RIGHT_THUMB"),
    "ds4": ("WEST", "SOUTH", "EAST", "NORTH", "LEFT_SHOULDER", "RIGHT_SHOULDER", "L2", "R2", "BACK", "START",
            "LEFT_THUMB", "RIGHT_THUMB", "GUIDE"),
}  # fmt: skip
ACTIONS = ("first person view", "weapon", "punch / confirm", "crouch / cancel", "item on or off", "item menu",
           "weapon on or off", "weapon menu", "codec", "left", "right", "up", "down", "pause menu")  # fmt: skip
CONFIG_OFFSET = 30


def wrapper_sections(text):
    """The controller sections of the GOG input wrapper's ini: ID -> {"line": n, "pad_button0": "pad_button2", ...}."""
    found, section = {}, None
    for number, line in enumerate(text.splitlines(), 1):
        if line.strip().startswith("["):
            section = {"line": number}
        elif section is not None and "=" in line:
            key, _, value = (part.strip() for part in line.partition("="))
            if key.lower() == "guid":
                found.setdefault(value[:8].upper(), section)
            else:
                section[key.lower()] = value.lower()
    return found


def game_buttons(data):
    """Action -> the button number the game's config file gives it, or None when the file does not look as expected."""
    size = CONFIG_OFFSET + 4 * len(ACTIONS)
    if len(data) < size:
        return None
    numbers = struct.unpack_from(f"<{len(ACTIONS)}I", data, CONFIG_OFFSET)
    return dict(zip(ACTIONS, numbers)) if max(numbers) < 64 else None


def pad_buttons(kind, section):
    """Game button number -> the button on this kind of pad that arrives as it, after the wrapper's renumbering."""
    arrives = {}
    for raw, name in enumerate(RAW[kind]):
        to = re.fullmatch(r"pad_button(\d+)", section.get(f"pad_button{raw}", f"pad_button{raw}"))
        if to:
            arrives.setdefault(int(to[1]), name)
    return arrives


def buttons_for_moves(actions, arrives):
    """The `buttons` a profile needs so that the AI's moves do what their names say. Missing ones stay out."""
    wanted = {"confirm": "punch / confirm", "cancel": "crouch / cancel", "crouch": "crouch / cancel"}
    found = {move: arrives.get(actions[action]) for move, action in wanted.items()}
    return {move: name for move, name in found.items() if name in BUTTONS}
