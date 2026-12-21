"""What a successful player did at a moment like this one, read from footage that shows their controller.

    python scripts/demo_memory.py TUTORIAL [RUN[@left,top,right,bottom] ...]

Give the game picture's box in pixels when a stream layout surrounds it: the radar is found relative to that box.

TUTORIAL draws the player's controller, so its presses are read directly. RUNs do not: movement is worked out from the
radar, where the map slides the opposite way to Snake. It builds the local examples and prints how far they agree.

The examples are saved beside Aether's other local data, never in the repository. A lookup, not a trained model.
"""

from __future__ import annotations

import json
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
PAUSE_S = 1.0  # the player letting go for this long, in play, is waiting on purpose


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


def map_lines(image):
    """The radar's wall lines as a 0/1 picture, or None when the radar is not on screen."""
    scope = radar(image)
    if scope is None:
        return None
    pixels = np.asarray(scope.resize((128, 96))).astype(np.int16)
    return ((pixels[..., 1] > 90) & (pixels[..., 1] - pixels[..., 0] > 50)).astype(np.float32)


def movement(before, after):
    """Which way Snake went between two radar maps, or None when still or unsure."""
    import cv2

    (dx, dy), sure = cv2.phaseCorrelate(before, after, cv2.createHanningWindow((128, 96), cv2.CV_32F))
    if sure < 0.2 or not 0.6 <= max(abs(dx), abs(dy)) <= 20:
        return None
    if abs(dy) >= abs(dx):
        return "forward" if dy > 0 else "back"
    return "left" if dx > 0 else "right"


def content_box(video):
    """(left, top, right, bottom) of what is not black bars, sampled across the video."""
    import cv2

    capture = cv2.VideoCapture(str(video))
    count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    brightest = None
    for n in range(1, 21):
        capture.set(cv2.CAP_PROP_POS_FRAMES, count * n // 22)
        ok, frame = capture.read()
        if ok:
            brightest = frame if brightest is None else np.maximum(brightest, frame)
    if brightest is None:
        raise ValueError(f"no readable frames in {video}")
    lit = brightest.max(2) > 24
    columns, rows = np.flatnonzero(lit.mean(0) > 0.05), np.flatnonzero(lit.mean(1) > 0.05)
    return int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1


def frames(video, per_second):
    """(seconds, RGB frame) at about per_second."""
    import cv2

    capture = cv2.VideoCapture(str(video))
    rate = capture.get(cv2.CAP_PROP_FPS)
    step = max(1, round(rate / per_second))
    index = 0
    while capture.grab():
        if index % step == 0:
            yield index / rate, cv2.cvtColor(capture.retrieve()[1], cv2.COLOR_BGR2RGB)
        index += 1


def game_picture(frame, box):
    left, top, right, bottom = box
    return Image.fromarray(frame[top:bottom, left:right])


def _gather(found, read=False):
    screens, radars, moves, times = zip(*found) if found else ((), (), (), ())
    return {
        "screen": np.array(screens),
        "radar": np.array(radars),
        "move": np.array(moves),
        "time": np.array(times),
        "read": np.full(len(found), read),
    }


def _example(image, move, when):
    screen, scope = keys(image)
    return screen, scope if scope is not None else np.zeros_like(screen), move, when


def build(video, per_second=4.0):
    """Examples from the tutorial that draws the controller."""
    found = []
    for when, frame in frames(video, per_second):
        move = pressed(frame)
        if move:
            height, width = frame.shape[:2]
            left, top, right, bottom = GAME_BOX
            box = int(left * width), int(top * height), int(right * width), int(bottom * height)
            found.append(_example(game_picture(frame, box), move, when))
    return _gather(found)


def build_from_radar(video, per_second=4.0, box=None):
    """Examples from any run that keeps the radar on screen: the picture, and where the map shows Snake went next."""
    box = box or content_box(video)
    found, last = [], None
    for when, frame in frames(video, per_second):
        image = game_picture(frame, box)
        lines = map_lines(image)
        if last and lines is not None and when - last[0] < 1.5 / per_second:
            move = movement(last[1], lines)
            if move:
                found.append(_example(last[2], move, last[0]))
        last = None if lines is None else (when, lines, image)
    return _gather(found, read=True)


def merge(parts):
    """One store from several videos; times are kept apart so that nearness in time only counts within a video."""
    return {
        name: np.concatenate(
            [part[name] + 100_000 * n if name == "time" else part[name] for n, part in enumerate(parts)]
        )
        for name in parts[0]
    }


def across(lookup, asked):
    """(answered, right) when the examples from one set of videos are asked about moments from another."""
    answered = right = 0
    for i, move in enumerate(asked["move"]):
        scope = asked["radar"][i]
        found = vote(lookup, (asked["screen"][i], scope if scope.any() else None))
        if found:
            answered += 1
            right += found[0] == move
    return answered, int(right)


def edge_move(row):
    """The one direction a recorded player input shows, or None. Sticks are (lx, ly, rx, ry); ly up is forward."""
    lx, ly = row.get("sticks", [0, 0])[:2]
    held = {b for b in row.get("buttons", []) if b.startswith("DPAD_")}
    found = {
        move
        for move, on in (
            ("forward", ly >= 0.5 or "DPAD_UP" in held),
            ("back", ly <= -0.5 or "DPAD_DOWN" in held),
            ("left", lx <= -0.5 or "DPAD_LEFT" in held),
            ("right", lx >= 0.5 or "DPAD_RIGHT" in held),
        )
        if on
    }
    return found.pop() if len(found) == 1 else None  # diagonals say too little


def _idle(row):
    """True when the row shows nothing held at all."""
    return not any(row.get("sticks", [])) and not row.get("buttons") and max(row.get("triggers", [0]), default=0) <= 0.3


def build_from_runs(root):
    """Training rows from the player's takeovers (human_edge rows that kept a screen), or None."""
    found = []
    for steps in sorted(Path(root).glob("*/steps.jsonl")):
        rows = []
        for line in steps.read_text(encoding="utf-8", errors="ignore").splitlines():
            try:
                row = json.loads(line)
                if row.get("kind") == "human_edge":
                    rows.append(row)
            except (ValueError, AttributeError):
                continue
        for row, after in zip(rows, [*rows[1:], None]):
            try:
                if not row.get("screen"):
                    continue
                move = edge_move(row)
                if not move and not (after and _idle(row) and float(after["t"]) - float(row["t"]) >= PAUSE_S):
                    continue
                with Image.open(steps.parent / row["screen"]) as picture:
                    image = picture.convert("RGB")
                    if not move and radar(image) is None:
                        continue  # a menu, cutscene or codec call: letting go there is not a choice about the guards
                    found.append(_example(image, move or "wait", float(row["t"])))
            except (OSError, ValueError, KeyError, TypeError):
                continue  # a torn line or a lost picture costs that row only
    return _gather(found) if found else None


def vote(examples, image_keys, skip=None):
    """(move, how many of the nearest agree, how many were near enough) or None."""
    screen, scope = image_keys
    kind = "radar" if scope is not None else "screen"
    likeness = examples[kind] @ (scope if scope is not None else screen)
    if skip is not None:
        likeness = np.where(skip, -1.0, likeness)
    read = examples.get("read", np.zeros(len(likeness), bool))
    for group in (~read, read):  # recorded presses first; movement read off a radar only when they have nothing
        best = np.argsort(np.where(group, likeness, -1.0))[::-1][:NEIGHBOURS]
        near = [i for i in best if group[i] and likeness[i] >= CLOSE[kind]]
        if len(near) >= 3:
            break
    else:
        return None
    move, count = Counter(str(examples["move"][i]) for i in near).most_common(1)[0]
    return move, count, len(near)


def advisor(path=STORE, runs=None):
    """A function from a game picture to a line for the model, or None when nothing has been learned."""
    parts = []
    if Path(path).is_file():
        with np.load(path) as data:
            parts.append({name: data[name] for name in data.files})
    own = build_from_runs(runs) if runs else None
    if own:
        parts.append(own)
    if not parts:
        return None
    examples = merge(parts) if len(parts) > 1 else parts[0]

    def advise(image):
        found = vote(examples, keys(image))
        if not found or found[1] * 2 <= found[2]:
            return ""
        move, count, near = found
        did = "stayed still and waited (choose wait)" if move == "wait" else f"moved {move}"
        return (
            f"Recorded play: at moments that looked like this, a successful player {did} ({count} of {near}). "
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
    tutorial = build(sys.argv[1])
    print("tutorial", agreement(tutorial))
    left, top, right, bottom = GAME_BOX
    build_box = (int(left * 1280), int(top * 720), int(right * 1280), int(bottom * 720))
    read = build_from_radar(sys.argv[1], box=build_box)
    pressed_at = dict(zip(np.round(tutorial["time"], 2), tutorial["move"]))
    both = [(pressed_at[t], m) for t, m in zip(np.round(read["time"], 2), read["move"]) if t in pressed_at]
    print(f"radar reading matches the recorded press on {sum(a == b for a, b in both)} of {len(both)} moments")
    runs = []
    for video in sys.argv[2:]:
        try:
            video, _, given = video.partition("@")
            box = tuple(int(n) for n in given.split(",")) if given else None
            part = build_from_radar(video, box=box)
        except ValueError as err:
            print(f"skipped: {err}")
            continue
        print(Path(video).name, "box", box or content_box(video), "examples", len(part["move"]))
        if len(part["move"]) >= 30:
            runs.append(part)
    if runs:
        others = merge(runs)
        print(
            "other players' runs asked about the tutorial (answered, right):",
            across(others, tutorial),
            Counter(map(str, others["move"])),
        )
    learned = merge([tutorial, *runs])
    STORE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(STORE, **learned)
    print("together", agreement(learned), STORE)
