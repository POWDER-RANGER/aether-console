"""What a successful player did at a moment like this one, read from footage that shows their controller.

    python scripts/demo_memory.py VIDEO        build the local examples and print how often they agree with the player

The examples are saved beside Aether's other local data, never in the repository. A lookup, not a trained model.
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from ai_player import radar
from PIL import Image, ImageDraw

STORE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "AetherGameCompanion" / "learned" / "mgs1-demos.npz"
# The layout of NickRPGreen's Dock tutorial (the pc source "nrg-pc-dock-tutorial"), as fractions of the video frame.
GAME_BOX = (0.0, 0.0, 1030 / 1280, 1.0)
PAD = {
    "forward": (1083 / 1280, 607 / 720),
    "back": (1083 / 1280, 631 / 720),
    "left": (1069 / 1280, 618 / 720),
    "right": (1096 / 1280, 618 / 720),
}
CLOSE = {"radar": 0.80, "screen": 0.75}  # least likeness worth mentioning
NEIGHBOURS = 7


def _unit(values):
    values = values.astype(np.float32).ravel()
    values -= values.mean()
    length = float(np.linalg.norm(values))
    return values / length if length else values


def keys(image):
    """(screen key, radar key or None): small normalised pictures whose dot product is their likeness."""
    screen = image.convert("L").resize((32, 24))
    ImageDraw.Draw(screen).rectangle((23, 0, 31, 7), fill=0)
    scope = radar(image)
    if scope is None:
        return _unit(np.asarray(screen)), None
    pixels = np.asarray(scope.resize((64, 48))).astype(np.int16)
    lines = ((pixels[..., 1] > 90) & (pixels[..., 1] - pixels[..., 0] > 50)).astype(np.uint8) * 255
    return _unit(np.asarray(screen)), _unit(np.asarray(Image.fromarray(lines).resize((32, 24))))


def pressed(frame):
    """The direction lit on the drawn controller, or None. frame is an RGB array."""
    height, width = frame.shape[:2]
    for move, (x, y) in PAD.items():
        r, g, b = frame[int(y * height) - 2 : int(y * height) + 3, int(x * width) - 2 : int(x * width) + 3].mean((0, 1))
        if r > 150 and g < 90 and b < 90:
            return move
    return None


def build(video, per_second=4.0):
    import cv2

    capture = cv2.VideoCapture(str(video))
    step = max(1, round(capture.get(cv2.CAP_PROP_FPS) / per_second))
    screens, radars, moves, times = [], [], [], []
    index = 0
    while capture.grab():
        if index % step == 0:
            frame = cv2.cvtColor(capture.retrieve()[1], cv2.COLOR_BGR2RGB)
            move = pressed(frame)
            if move:
                height, width = frame.shape[:2]
                left, top, right, bottom = GAME_BOX
                game = frame[int(top * height) : int(bottom * height), int(left * width) : int(right * width)]
                screen, scope = keys(Image.fromarray(game))
                screens.append(screen)
                radars.append(scope if scope is not None else np.zeros_like(screen))
                moves.append(move)
                times.append(index / capture.get(cv2.CAP_PROP_FPS))
        index += 1
    return {"screen": np.array(screens), "radar": np.array(radars), "move": np.array(moves), "time": np.array(times)}


def vote(examples, image_keys, skip=None):
    """(move, how many of the nearest agree, how many were near enough) or None."""
    screen, scope = image_keys
    kind = "radar" if scope is not None else "screen"
    likeness = examples[kind] @ (scope if scope is not None else screen)
    if skip is not None:
        likeness = np.where(skip, -1.0, likeness)
    near = [i for i in np.argsort(likeness)[::-1][:NEIGHBOURS] if likeness[i] >= CLOSE[kind]]
    if len(near) < 3:
        return None
    move, count = Counter(str(examples["move"][i]) for i in near).most_common(1)[0]
    return move, count, len(near)


def advisor(path=STORE):
    """A function from a game picture to a line for the model, or None when nothing has been learned."""
    if not Path(path).is_file():
        return None
    with np.load(path) as data:
        examples = {name: data[name] for name in data.files}

    def advise(image):
        found = vote(examples, keys(image))
        if not found or found[1] * 2 <= found[2]:
            return ""
        move, count, near = found
        return (
            f"Recorded play: at moments that looked like this, a successful player moved {move} ({count} of {near}). "
            "Prefer that unless the picture shows it is blocked or dangerous."
        )

    return advise


def agreement(examples, gap=15.0):
    """How often the vote matches the player, never consulting anything within gap seconds of the moment asked."""
    answered = right = 0
    for i, when in enumerate(examples["time"]):
        scope = examples["radar"][i]
        found = vote(
            examples, (examples["screen"][i], scope if scope.any() else None), np.abs(examples["time"] - when) < gap
        )
        if found:
            answered += 1
            right += found[0] == examples["move"][i]
    usual = Counter(map(str, examples["move"])).most_common(1)[0]
    return {
        "examples": len(examples["move"]),
        "answered": answered,
        "right": int(right),
        "always_" + usual[0]: usual[1],
    }


if __name__ == "__main__":
    learned = build(sys.argv[1])
    STORE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(STORE, **learned)
    print(agreement(learned))
    print(Counter(map(str, learned["move"])), "radar", int(sum(r.any() for r in learned["radar"])), STORE)
