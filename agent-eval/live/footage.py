"""Public gameplay footage for the perception set: fetch, cut the Dock segment, extract frames, crop the game.

python footage.py fetch [--only ID]      download each listed video into the cache (needs yt-dlp and YouTube access)
python footage.py frames --fps 2         extract frames of each Dock segment, cropped to its game_box
python footage.py score                  run every recognizer on the committed labels and print the per-fact table
python footage.py template --only ID     empty label rows for each extracted frame, in the cache (labelling/ID.jsonl)
python footage.py sheets --only ID       contact sheets with enlarged radar insets, in the cache (sheets/ID/)
python footage.py check                  check every committed label file; print coverage per fact
python footage.py accept PATH            move the filled rows of a checked work file into the committed labels

The cache is AETHER_FOOTAGE_CACHE, else ~/.cache/aether-footage: outside the repository, never committed. Labels
live in game-packs/<profile>/perception/labels/*.jsonl and name frames by their path under the cache.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

SCHEMA = "aether.footage_sources.v1"


def cache_dir() -> Path:
    return Path(os.environ.get("AETHER_FOOTAGE_CACHE") or Path.home() / ".cache" / "aether-footage")


def pack_dir(profile: str = "mgs1") -> Path:
    return ROOT / "game-packs" / profile / "perception"


def load_sources(profile: str = "mgs1", path: Path | None = None) -> list[dict]:
    doc = json.loads((path or pack_dir(profile) / "footage-sources.json").read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA:
        raise ValueError(f"footage sources schema is not {SCHEMA}")
    ids = set()
    for s in doc["sources"]:
        if s["id"] in ids:
            raise ValueError(f"source {s['id']} repeated")
        ids.add(s["id"])
        if not str(s.get("url", "")).startswith("https://"):
            raise ValueError(f"source {s['id']}: url must be https")
        for key, n in (("dock", 2), ("game_box", 4)):
            v = s.get(key)
            if v is not None and (
                not isinstance(v, list) or len(v) != n or not all(isinstance(x, (int, float)) for x in v)
            ):
                raise ValueError(f"source {s['id']}: {key} must be null or {n} numbers")
        if s.get("dock") and s["dock"][1] <= s["dock"][0]:
            raise ValueError(f"source {s['id']}: dock end must be after its start")
    return doc["sources"]


def frame_name(t: float) -> str:
    return f"{t:09.2f}.png"


def fetch(source: dict, cache: Path, ytdlp: str = "yt-dlp") -> Path:
    """Download one video (best video stream up to 1080p, no audio) into cache/videos/<id>.mp4."""
    out = cache / "videos" / f"{source['id']}.mp4"
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ytdlp, "-f", "bv*[height<=1080][ext=mp4]/bv*[height<=1080]", "--no-playlist", "-o", str(out), source["url"]]
    subprocess.run(cmd, check=True)
    return out


def extract_commands(source: dict, video: Path, out_dir: Path, fps: float, ffmpeg: str = "ffmpeg") -> list[str]:
    start, end = source["dock"]
    vf = [f"fps={fps}"]
    if source.get("game_box"):
        left, top, right, bottom = (int(v) for v in source["game_box"])
        vf.append(f"crop={right - left}:{bottom - top}:{left}:{top}")
    return [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{start}", "-to", f"{end}", "-i", str(video),
        "-vf", ",".join(vf), "-start_number", "0", str(out_dir / "f%06d.png"),
    ]  # fmt: skip


def extract(source: dict, video: Path, cache: Path, fps: float = 2.0, ffmpeg: str = "ffmpeg") -> list[Path]:
    """Frames of the Dock segment, renamed to their time in the video (seconds), under cache/frames/<id>/."""
    if not source.get("dock"):
        raise ValueError(f"source {source['id']}: no Dock segment yet")
    out_dir = cache / "frames" / source["id"]
    tmp = out_dir / "_tmp"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    subprocess.run(extract_commands(source, video, tmp, fps, ffmpeg), check=True)
    made = []
    for i, f in enumerate(sorted(tmp.glob("f*.png"))):
        t = source["dock"][0] + i / fps
        dst = out_dir / frame_name(t)
        f.replace(dst)
        made.append(dst)
    tmp.rmdir()
    return made


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--only")
    fr = sub.add_parser("frames")
    fr.add_argument("--fps", type=float, default=2.0)
    fr.add_argument("--only")
    sub.add_parser("score")
    for name in ("template", "sheets"):
        sub.add_parser(name).add_argument("--only", required=True)
    sub.add_parser("check")
    sub.add_parser("accept").add_argument("work", type=Path)
    args = ap.parse_args(argv)
    cache = cache_dir()
    sources = load_sources()
    if args.cmd in ("template", "sheets", "check", "accept"):
        return _labelling(args, cache, sources)
    if args.cmd == "score":
        import perception as pc
        from PIL import Image

        rows = pc.load_rows(sorted((pack_dir() / "labels").glob("*.jsonl")))
        scores = pc.score(rows, lambda p: Image.open(cache / p).convert("RGB"))
        for r in pc.report(scores):
            print(json.dumps(r))
        gates = pc.usable_gates(pc.usable_facts(scores))
        print(
            json.dumps({"gates": {g: ("usable" if not miss else f"missing {list(miss)}") for g, miss in gates.items()}})
        )
        return 0
    for s in sources:
        if args.only and s["id"] != args.only:
            continue
        if args.cmd == "fetch":
            print(s["id"], fetch(s, cache))
        elif s.get("dock"):
            video = cache / "videos" / f"{s['id']}.mp4"
            print(s["id"], len(extract(s, video, cache, args.fps)), "frames")
    return 0


def _labelling(args, cache: Path, sources: list[dict]) -> int:
    import labelling as lb

    known = [s["id"] for s in sources]
    labels_dir = pack_dir() / "labels"
    if args.cmd == "check":
        import perception as pc

        problems, rows = [], []
        for path in sorted(labels_dir.glob("*.jsonl")):
            found = lb.check_rows(path.read_text(encoding="utf-8").splitlines(), known, str(path.relative_to(ROOT)))
            problems += found
            if not found:
                rows += pc.load_rows([path])
        for p in problems:
            print(p)
        for c in lb.coverage(rows):
            print(json.dumps(c))
        return 1 if problems else 0
    if args.cmd == "accept":
        target, added, problems = lb.accept(args.work, labels_dir, known)
        for p in problems:
            print(p)
        if target:
            print(f"{added} rows into {target.relative_to(ROOT)}")
        return 1 if problems else 0
    if args.only not in known:
        print(f"unknown source {args.only!r}")
        return 1
    frames = sorted((cache / "frames" / args.only).glob("*.png"))
    if not frames:
        print(f"no frames for {args.only}; run `footage.py frames --only {args.only}` first")
        return 1
    if args.cmd == "template":
        work = cache / "labelling" / f"{args.only}.jsonl"
        if work.exists():
            print(f"{work} exists; finish or remove it first")
            return 1
        print(lb.write_jsonl(work, lb.template(args.only, frames)))
    else:
        for path in lb.contact_sheet(frames, cache / "sheets" / args.only, args.only):
            print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
