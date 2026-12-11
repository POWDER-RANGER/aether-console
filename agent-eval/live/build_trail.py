"""Build a waypoint trail from a recorded human run (watch_play.py JSONL). Positions only, no frames.
python build_trail.py <run.jsonl> <out.json> [--stage s00a] [--start-t 5.7] [--spacing 500] [--keep 0-160,300-304]
The trail keeps the order walked, drops the standing-still stretches, and marks `crawl` where the height is far
below the walking height (the water pipe), so the navigator can crouch there."""

import json
import math
import sys

CRAWL_Y = 600  # height value below which the player was in a pipe or vent (walking height reads about 1100)


def build(rows, stage="s00a", start_t=0.0, spacing=500.0):
    pts = []
    for r in rows:
        s = r.get("s")
        if not s or s[0] != stage or r["t"] < start_t:
            continue
        x, y, z = s[1], s[2], s[3]
        if pts and math.hypot(x - pts[-1]["x"], z - pts[-1]["z"]) < spacing:
            continue
        pts.append({"x": x, "z": z, "y": y, "crawl": y < CRAWL_Y, "t": round(r["t"], 1)})
    last = [r for r in rows if r.get("s") and r["s"][0] == stage]
    if last and pts and (last[-1]["s"][1], last[-1]["s"][3]) != (pts[-1]["x"], pts[-1]["z"]):
        s = last[-1]["s"]
        pts.append({"x": s[1], "z": s[3], "y": s[2], "crawl": False, "t": round(last[-1]["t"], 1), "final": True})
    return pts


def main():
    src, dst = sys.argv[1], sys.argv[2]
    arg = lambda n, d: sys.argv[sys.argv.index(n) + 1] if n in sys.argv else d  # noqa: E731
    rows = [json.loads(line) for line in open(src, encoding="utf-8")]
    pts = build(rows, arg("--stage", "s00a"), float(arg("--start-t", 0)), float(arg("--spacing", 500)))
    if "--keep" in sys.argv:  # drop alert-evasion loops and waiting: keep only these index ranges, in order
        keep = []
        for part in arg("--keep", "").split(","):
            lo, _, hi = part.partition("-")
            keep += range(int(lo), int(hi or lo) + 1)
        pts = [pts[i] for i in keep if i < len(pts)]
    out = {
        "schema": "aether.trail.v1",
        "stage": arg("--stage", "s00a"),
        "source": "one recorded human run on the stock copy, 2026-12-10 (positions only)",
        "axes": {"DPAD_UP": "-z", "DPAD_DOWN": "+z", "DPAD_LEFT": "-x", "DPAD_RIGHT": "+x"},
        "points": pts,
    }
    json.dump(out, open(dst, "w"), indent=1)
    print(len(pts), "waypoints")


if __name__ == "__main__":
    main()
