import argparse
import json
import zipfile
from pathlib import Path

P1 = (
    "UP",
    "DOWN",
    "LEFT",
    "RIGHT",
    "SELECT",
    "START",
    "SQUARE",
    "TRIANGLE",
    "CIRCLE",
    "CROSS",
    "L1",
    "R1",
    "L2",
    "R2",
    "L3",
    "R3",
    "MODE",
)


def frames(path):
    with zipfile.ZipFile(path) as z, z.open("Input Log.txt") as stream:
        sep = b"|"
        n = 0
        for line in stream:
            if not line.startswith(sep):
                continue
            fields = line.decode("ascii").rstrip("\r\n").split("|")
            if len(fields) != 5:
                raise ValueError(f"Unexpected format at frame {n}")
            vals = fields[2].split(",", 4)
            buttons = vals[4]
            if len(buttons) != 17:
                raise ValueError(f"Invalid button count at {n}")
            yield n, tuple(int(v) for v in vals[:4]), tuple(name for name, value in zip(P1, buttons) if value != ".")
            n += 1


def same(a, b):
    return a[1:] == b[1:]


def chunks(path, start, end):
    result = []
    run = None
    for fr, axes, btn in frames(path):
        if fr >= end:
            break
        if fr < start:
            continue
        if run and run["axes"] == axes and run["buttons"] == btn:
            run["end_frame_exclusive"] = fr + 1
            continue
        run = dict(start_frame=fr, end_frame_exclusive=fr + 1, axes=axes, buttons=btn)
        result.append(run)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("bk2", type=Path)
    p.add_argument("start", type=int)
    p.add_argument("end", type=int)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    out = chunks(a.bk2, a.start, a.end)
    if a.out:
        a.out.write_text(
            json.dumps({"source_rate_nominal_hz": 60, "matching_state_required": True, "runs": out}, indent=2),
            encoding="utf-8",
        )
    else:
        for item in out:
            if item["end_frame_exclusive"] - item["start_frame"] >= 3 and (
                item["buttons"] or item["axes"] != (128, 128, 128, 128)
            ):
                print(json.dumps(item, separators=(",", ":")))
