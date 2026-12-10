"""Replay recorded frames through the perceive-decide-act core. Sends no input.

Usage (on the PC that holds the recordings; recordings are personal and never go in the repository):

    python agent-eval/live/replay_frames.py <folder of PNG/JPG frames | recording.mp4> [--fps 4] [--out FILE]

For an .mp4 the frames are pulled with ffmpeg at --fps into a temporary folder. Each frame gets one line of
JSON: the scene the classifier saw, motion since the frame before, cone directions on the radar, and what the
agent would do next with its reason. The log goes outside the repository (the run-record folder by default).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import agent_core as ac  # noqa: E402
from mgs_dock_brain import ROUTE, scene_motion  # noqa: E402
from PIL import Image  # noqa: E402

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".bmp"}


def frame_paths(source: Path, fps: float, work: Path):
    if source.is_dir():
        return sorted(p for p in source.iterdir() if p.suffix.lower() in IMAGE_TYPES)
    from recorder import ffmpeg

    tool = ffmpeg()
    if tool is None:
        raise SystemExit("ffmpeg not found: export frames to a folder first")
    subprocess.run([tool, "-v", "error", "-i", str(source), "-vf", f"fps={fps}", str(work / "f%05d.png")], check=True)
    return sorted(work.glob("f*.png"))


def run(paths, classify, skip_action=None, fps=4.0):
    """Replay is open loop: the recording does not react to the agent. One step stands for one frame interval,
    so the agent's goal clock runs at the recording's pace instead of racing through the route."""
    agent = ac.Agent(ac.goals_from_route(ROUTE), skip_action=skip_action, hold_s=1.0 / fps)
    previous = None
    for i, path in enumerate(paths):
        with Image.open(path) as im:
            im = im.convert("RGB")
            s = ac.perceive(im, previous, classify, scene_motion, dt=1.0 / fps)
            d = agent.step(s)
            previous = im.copy()
        yield {
            "frame": i,
            "file": Path(path).name,
            "scene": s.scene,
            "motion": round(s.motion, 4),
            "cut": s.cut,
            "stale": s.stale,
            "phase": agent.phase,
            "cones": sorted(s.cones),
            "step": agent.index,
            "decision": d.kind,
            "action": d.action,
            "expect": d.expect,
            "reason": d.reason,
            "score": round(agent.score, 2),
        }


def main(argv=None):
    from run_record import default_root
    from scene_watch import classify

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("source", type=Path)
    ap.add_argument("--fps", type=float, default=4.0)
    ap.add_argument("--skip-action", default=None, help="mapped skip key, once verified on the PC build")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)
    out = args.out or default_root() / f"replay_{args.source.stem}.jsonl"
    if HERE.parent.parent in out.resolve().parents:
        raise SystemExit("replay logs stay outside the repository")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        paths = frame_paths(args.source, args.fps, Path(work))
        with out.open("w", encoding="utf-8") as fh:
            for row in run(paths, classify, args.skip_action, args.fps):
                fh.write(json.dumps(row) + "\n")
    print(out)


if __name__ == "__main__":
    main()
