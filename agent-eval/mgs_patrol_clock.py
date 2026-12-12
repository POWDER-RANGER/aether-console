"""A per-waypoint patrol clock, aligned to verified gameplay spawn.

A time bin is only a prior: one vote per game attempt; never bypass live radar.
"""

import json
import os
import time
import uuid
from pathlib import Path


class PatrolClock:
    def __init__(self, path, profile, *, now=time.monotonic):
        self.path = Path(path)
        self.profile = profile
        self.now = now
        self.epoch = None
        self.runs = []
        self.live = None
        try:
            j = json.loads(self.path.read_text(encoding="utf8"))
            if j.get("schema") == 1 and j.get("profile") == profile:
                self.runs = j["runs"][-30:]
        except (ValueError, OSError, TypeError):
            pass

    def start(self):
        self.finish()
        self.epoch = self.now()
        self.live = {"id": uuid.uuid4().hex, "bins": {}, "cones": {}}

    def elapsed(self):
        return None if self.epoch is None else round(self.now() - self.epoch, 3)

    def observe(self, waypoint, direction, blocked, cones=()):
        t = self.elapsed()
        if self.live is None or t is None or not 0 <= t < 120:
            return
        k = f"{waypoint}:{direction}:{int(t)}"
        old = self.live["bins"].get(k)
        # If any sample saw a cone, do not call this bin clear.
        self.live["bins"][k] = bool(blocked or old)
        if cones:
            self.live["cones"][k] = cones

    def forecast(self, waypoint, direction, max_ahead=15):
        t = self.elapsed()
        if t is None:
            return None
        for slot in range(int(t), min(120, int(t) + max_ahead + 1)):
            k = f"{waypoint}:{direction}:{slot}"
            votes = [r["bins"][k] for r in self.runs if k in r["bins"]]
            if len(votes) >= 3 and votes.count(False) / len(votes) >= 0.8:
                return {
                    "second": slot,
                    "attempts": len(votes),
                    "clear_ratio": round(votes.count(False) / len(votes), 2),
                }
        return None

    def finish(self):
        if self.live is None:
            return
        if self.live["bins"]:
            self.runs = (self.runs + [self.live])[-30:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"schema": 1, "profile": self.profile, "runs": self.runs}, indent=2), encoding="utf8"
            )
            os.replace(tmp, self.path)
        self.epoch = None
        self.live = None


def cone_centers(im):
    """Positions of candidate cyan radar blobs, not identities or exact guard positions."""
    import cv2
    import numpy as np

    a = np.asarray(im.resize((320, 240)).convert("RGB"), dtype=np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(a, 2, 0)
    mask = ((b > 59) & (g > 47) & (b - r > 24) & (g - r > 21)).astype(np.uint8)
    n, _, stats, centers = cv2.connectedComponentsWithStats(mask, connectivity=8)
    return [
        [round(float(centers[i, 0] - 35), 1), round(float(centers[i, 1] - 26), 1)]
        for i in range(1, n)
        if 7 <= stats[i, 4] <= 280
    ][:8]
