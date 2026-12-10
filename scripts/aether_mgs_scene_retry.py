"""Game-only retry recognition. No frame or save data stored."""

import numpy as np


def pixels(im):
    return np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)


def continue_selected(im):
    a = pixels(im)
    if float(a[:76].mean()) > 1 or float(a[168:].mean()) > 1:
        return False

    def cyan(x, y, u, v):
        r, g, b = np.moveaxis(a[y:v, x:u], 2, 0)
        return int(np.sum((g > 48) & (g - r > 30) & (b - r > 30)))

    left = cyan(63, 125, 126, 139)
    right = cyan(195, 125, 270, 139)
    return left >= 120 and left > right * 2.5 and cyan(20, 85, 300, 141) >= 350


def dock_spawn_metrics(im):
    a = pixels(im)

    def m(x, y, u, v):
        return float(a[y:v, x:u].mean())

    # Pipe on the left, tank in upper middle, dry floor and dark water to the right.
    q = a[15:68, 234:304]
    r, g, b = np.moveaxis(q, 2, 0)
    return (
        m(61, 38, 117, 65),
        m(123, 59, 163, 88),
        m(82, 104, 131, 147),
        m(254, 112, 298, 163),
        m(61, 177, 153, 201),
        m(143, 110, 170, 139),
        int(np.sum((g - r > 8) & (g - b > 4) & (g > 26))),
    )


def dock_spawn(im):
    pipe, tank, floor, water, edge, avatar, radar = dock_spawn_metrics(im)
    return (
        12 < pipe < 62
        and 18 < tank < 68
        and 17 < floor < 67
        and water < 35
        and floor > water + 8
        and edge > 16
        and 12 < avatar < 68
        and radar >= 12
    )


class Stable:
    def __init__(self, minimum=2):
        self.n = 0
        self.minimum = minimum

    def check(self, ok):
        self.n = self.n + 1 if ok else 0
        return self.n >= self.minimum
