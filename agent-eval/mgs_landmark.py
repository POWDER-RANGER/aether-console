"""Recognize the crate-and-rail camera at the south turn. No frame storage."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class CrateTurn:
    from_index: int
    next_index: int
    frames: int


def crate_rail_seen(im):
    a = np.asarray(im.resize((320, 240)).convert("RGB"), dtype=float)

    def matches(offset, dy):
        def rgb(x, y, w, h):
            return np.median(a[y + dy : y + h + dy, x + offset : x + w + offset], axis=(0, 1))

        top = rgb(204, 77, 27, 9)
        face = rgb(204, 88, 22, 17)
        base = rgb(200, 112, 32, 17)
        stack = rgb(152, 70, 27, 15)
        right = rgb(251, 80, 23, 18)
        rail = rgb(191, 160, 37, 10)
        low = rgb(202, 184, 32, 18)
        return bool(
            70 <= top[0] <= 119
            and 89 <= top[1] <= 140
            and 82 <= top[2] <= 140
            and 11 <= top[1] - top[0] <= 37
            and top[1] - face[1] > 12
            and top[0] - stack[0] > 30
            and face[1] - base[1] > 20
            and right[2] - right[0] > 17
            and rail[1] < 68
            and low[1] > rail[1] + 12
        )

    # The follow camera pans horizontally as Snake approaches the same crate.
    return any(matches(x, y) for y in (0, 4, -4, 8, -8) for x in (0, -8, 8, -16, 16, -24, 24))


class Cue:
    def __init__(self, route):
        self.route = route
        self.n = 0

    def step(self, im, at, alert=False):
        ok = not alert and at == self.route.from_index and crate_rail_seen(im)
        self.n = self.n + 1 if ok else 0
        return self.n >= self.route.frames
