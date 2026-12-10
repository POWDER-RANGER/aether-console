"""Radar odometry for top-down radar HUDs (title-agnostic core, calibrated per Game Pack).

The radar is drawn centred on the player and scrolls with them, so the player's position on the stage map is the
offset at which the current radar picture lines up with a map stitched from earlier pictures. Walls are drawn as
thin lines in a fixed colour; enemy cones, the player dot and alert tint are masked out. Registration is an
integer shift search around the last position, scored by wall-pixel overlap (exact on a pixel-rendered HUD).

The stitched map, its origin and any named points are plain JSON/PNG data that belong to a Game Pack, never to
the console shell.
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np


@dataclass
class RadarSpec:
    box: tuple  # (left, top, right, bottom) in client pixels at the reference size
    ref_size: tuple = (800, 600)
    wall_min_g: int = 70
    wall_g_over_r: int = 40
    wall_g_over_b: int = 25

    def crop(self, im):
        if im.size != tuple(self.ref_size):
            im = im.resize(self.ref_size)
        return np.asarray(im.crop(self.box).convert("RGB")).astype(np.int16)

    def walls(self, a):
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        return (g >= self.wall_min_g) & (g - r >= self.wall_g_over_r) & (g - b >= self.wall_g_over_b)

    def cones(self, a):
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        return (b > 59) & (g > 47) & (b - r > 24) & (g - r > 21) & (np.abs(g - b) < 60)

    def alert(self, a):
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        return int(np.count_nonzero((r > 85) & (r > 2 * g + 25) & (r > 2 * b + 25)))


@dataclass
class Fix:
    x: int
    y: int
    score: float  # share of current wall pixels that land on known map walls
    walls: int
    new: bool = False


@dataclass
class RadarMap:
    spec: RadarSpec
    size: int = 1600
    acc: np.ndarray = None
    pos: tuple = None
    points: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.acc is None:
            self.acc = np.zeros((self.size, self.size), np.uint16)

    def _paste(self, m, x, y):
        h, w = m.shape
        y0, x0 = y - h // 2, x - w // 2
        if x0 < 0 or y0 < 0 or x0 + w > self.size or y0 + h > self.size:
            return False
        region = self.acc[y0 : y0 + h, x0 : x0 + w]
        np.add(region, m, out=region, where=region < np.iinfo(region.dtype).max)
        return True

    def known(self):
        return self.acc >= 2

    def locate(self, m, around, radius):
        h, w = m.shape
        known = self.acc > 0
        ys, xs = np.nonzero(m)
        if len(ys) < 15:
            return None
        best = None
        cx, cy = around
        for dy in range(-radius, radius + 1):
            for dx in range(-radius, radius + 1):
                x, y = cx + dx, cy + dy
                if x - w // 2 < 0 or y - h // 2 < 0 or x - w // 2 + w > self.size or y - h // 2 + h > self.size:
                    continue
                yy = ys + y - h // 2
                xx = xs + x - w // 2
                ok = (yy >= 0) & (yy < self.size) & (xx >= 0) & (xx < self.size)
                s = int(np.count_nonzero(known[yy[ok], xx[ok]]))
                if best is None or s > best[0] or (s == best[0] and abs(dx) + abs(dy) < best[3]):
                    best = (s, x, y, abs(dx) + abs(dy))
        if best is None:
            return None
        s, x, y, _ = best
        return Fix(x, y, s / max(1, len(ys)), len(ys))

    def update(self, im, radius=12, learn=True, min_score=0.55):
        a = self.spec.crop(im)
        m = self.spec.walls(a)
        if int(m.sum()) < 15 or self.spec.alert(a) > 80:
            return None
        if self.pos is None:
            if np.any(self.acc):
                return self.relocate(im, min_score=min_score)
            origin = (self.size // 2, self.size // 2)
            if not learn or not self._paste(m, *origin):
                return None
            self.pos = origin
            return Fix(*self.pos, 1.0, int(m.sum()), True)
        f = self.locate(m, self.pos, radius)
        if f is None or f.score < min_score:
            return f
        self.pos = (f.x, f.y)
        if learn:
            self._paste(m, f.x, f.y)
        return f

    def relocate(self, im, radius=None, min_score=0.55):
        """Global search (e.g. at spawn against a stored map)."""
        a = self.spec.crop(im)
        m = self.spec.walls(a)
        if int(m.sum()) < 15 or self.spec.alert(a) > 80:
            return None
        ys, xs = np.nonzero(self.acc)
        if len(ys) == 0:
            return None
        c = ((int(xs.min()) + int(xs.max())) // 2, (int(ys.min()) + int(ys.max())) // 2)
        r = radius or max(int(xs.max() - xs.min()), int(ys.max() - ys.min())) // 2 + 20
        coarse = None
        step = 3
        h, w = m.shape
        known = self.acc > 0
        yy0, xx0 = np.nonzero(m)
        for y in range(c[1] - r, c[1] + r + 1, step):
            for x in range(c[0] - r, c[0] + r + 1, step):
                yy = yy0 + y - h // 2
                xx = xx0 + x - w // 2
                ok = (yy >= 0) & (yy < self.size) & (xx >= 0) & (xx < self.size)
                s = int(np.count_nonzero(known[yy[ok], xx[ok]]))
                if coarse is None or s > coarse[0]:
                    coarse = (s, x, y)
        f = self.locate(m, coarse[1:], step)
        if f is None or f.score < min_score:
            return None
        self.pos = (f.x, f.y)
        return f

    def cones_world(self, im):
        """Cone pixels in map coordinates (for path checks)."""
        a = self.spec.crop(im)
        c = self.spec.cones(a)
        ys, xs = np.nonzero(c)
        h, w = c.shape
        return xs + self.pos[0] - w // 2, ys + self.pos[1] - h // 2

    def save(self, folder):
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        ys, xs = np.nonzero(self.acc)
        if not len(xs):
            raise ValueError("cannot save an empty radar map")
        x0, y0, x1, y1 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        np.save(folder / "radar-map.npy", (self.acc[y0:y1, x0:x1] >= 2).astype(np.uint8))
        meta = {"origin": [x0, y0], "size": self.size, "box": list(self.spec.box), "points": self.points}
        (folder / "radar-map.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")

    @classmethod
    def load(cls, folder, spec=None):
        folder = Path(folder)
        meta = json.loads((folder / "radar-map.json").read_text(encoding="utf-8"))
        spec = spec or RadarSpec(tuple(meta["box"]))
        rm = cls(spec, meta["size"])
        crop = np.load(folder / "radar-map.npy").astype(np.uint16) * 3
        x0, y0 = meta["origin"]
        rm.acc[y0 : y0 + crop.shape[0], x0 : x0 + crop.shape[1]] = crop
        rm.points = meta.get("points", {})
        return rm
