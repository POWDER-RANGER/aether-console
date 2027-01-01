"""Which controller buttons the AI's moves press in a game, and what the game's own files say about them.

A profile may carry an `ai_pad` section. Without one the AI's moves press the usual buttons. Nothing here sends input.
"""

import re
import struct
from dataclasses import dataclass

from aether.control.intent import BUTTONS

MOVES_WITH_A_BUTTON = ("confirm", "cancel", "crouch")


@dataclass(frozen=True)
class AiPad:
    buttons: tuple[tuple[str, str], ...] = ()  # (move, button) where the game differs from ai_player.MOVES
    one_controller: bool = False  # it keeps the first controller it finds, so it needs the switch in pad_turn_kit.py


DEFAULT = AiPad()


def of(card):
    return card.ai_pad if card else DEFAULT


def from_profile(section):
    """Raises ValueError with words for the player when the section is wrong."""
    if section is None:
        return DEFAULT
    if not isinstance(section, dict) or set(section) - {"buttons", "one_controller"}:
        raise ValueError("'ai_pad' may only hold buttons and one_controller")
    buttons, one = section.get("buttons", {}), section.get("one_controller", False)
    if not isinstance(one, bool):
        raise ValueError("'ai_pad' one_controller must be true or false")
    if not isinstance(buttons, dict) or any(
        move not in MOVES_WITH_A_BUTTON or button not in BUTTONS for move, button in buttons.items()
    ):
        raise ValueError(f"'ai_pad' buttons must name {', '.join(MOVES_WITH_A_BUTTON)} and a controller button each")
    return AiPad(tuple(sorted(buttons.items())), one)


# -- what the game's own files say, for scripts/pad_turn_kit.py. Read only. --------------------------------------------

# The AI's button that reaches the game as button 0, 1, 2... This is NUMBERED in game-packs/mgs1/pad-turn/src/pad_turn.c,
# and tests/pad_turn holds the two together. 6 and 7 are the triggers.
AS_GAME_BUTTON = ("SOUTH", "EAST", "WEST", "NORTH", "LEFT_SHOULDER", "RIGHT_SHOULDER", None, None, "BACK", "START",
                  "LEFT_THUMB", "RIGHT_THUMB", "GUIDE")  # fmt: skip
DUALSENSE_ID = "0CE6054C"
DUALSENSE = ("square", "cross", "circle", "triangle", "L1", "R1", "L2", "R2", "create", "options", "L3", "R3", "PS",
             "touchpad")  # fmt: skip  # the order in which Windows numbers its buttons for DirectInput
ACTIONS = ("first person view", "weapon", "punch / confirm", "crouch / cancel", "item on or off", "item menu",
           "weapon on or off", "weapon menu", "codec", "left", "right", "up", "down", "pause menu")  # fmt: skip
WANTED = {"confirm": "punch / confirm", "cancel": "crouch / cancel", "crouch": "crouch / cancel"}
CONFIG_OFFSET = 30
# Live mgs.cfg binds left/right/up/down to 54/50/48/52. Those sit outside button numbers 0-31 and step by 2
# in hat order (up, right, down, left). The pad-turn DLL delivers that hat as the POV, and leaves it centred
# when the AI only moves the stick. Movement mapped to these codes therefore needs the D-pad.
POV = {48: "DPAD_UP", 50: "DPAD_RIGHT", 52: "DPAD_DOWN", 54: "DPAD_LEFT"}
DIRECTIONS = {"left": "left", "right": "right", "up": "up", "down": "down"}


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


def ai_buttons(actions):
    """The `buttons` a profile needs so that the AI's moves do what their names say. Missing ones stay out."""
    numbered = dict(enumerate(AS_GAME_BUTTON))
    found = {move: numbered.get(actions[action]) for move, action in WANTED.items()}
    return {move: name for move, name in found.items() if name}


def walks_on_the_hat(actions):
    """True when the config maps every direction to the POV hat rather than to a stick axis."""
    if not actions:
        return False
    return all(actions.get(name) in POV for name in DIRECTIONS)


def read_game(folder):
    """Buttons and walking controls from the game's own mgs.cfg, or empty when the file cannot be read."""
    config = folder / "mgs.cfg"
    if not config.is_file():
        return {}, False
    actions = game_buttons(config.read_bytes())
    if not actions:
        return {}, False
    return ai_buttons(actions), walks_on_the_hat(actions)


def players_button(section, number):
    """The DualSense button that the wrapper hands the game as this number."""
    for raw, name in enumerate(DUALSENSE):
        to = re.fullmatch(r"pad_button(\d+)", section.get(f"pad_button{raw}", f"pad_button{raw}"))
        if to and int(to[1]) == number:
            return name
    return None
