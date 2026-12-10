"""Window recording for live trials (ffmpeg gdigrab of one window by title).

Recordings are personal captures: they go to a folder outside the repository (default
%USERPROFILE%/Videos/Aether-runs) and must never be committed. File names carry date, time, brain and attempt,
e.g. 2026-12-09_1530_revised_attempt03.mp4.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

DEFAULT_DIR = Path(os.environ.get("AETHER_RUNS_DIR", Path.home() / "Videos" / "Aether-runs"))


def ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    winget = Path.home() / "AppData/Local/Microsoft/WinGet/Links/ffmpeg.exe"
    return str(winget) if winget.exists() else None


def name(brain, attempt, when=None, folder=DEFAULT_DIR):
    stamp = time.strftime("%Y-%m-%d_%H%M", time.localtime(when))
    return Path(folder) / f"{stamp}_{brain}_attempt{attempt:02d}.mp4"


def source_args(title, region=None):
    """gdigrab input: one window by title, or a desktop region (x, y, w, h) for windows whose surface
    gdigrab cannot read by title (the stock game's client). Sizes are rounded down to even for x264."""
    if region is None:
        return ["-i", f"title={title}"]
    x, y, wd, ht = (int(v) for v in region)
    wd, ht = wd - wd % 2, ht - ht % 2
    if wd < 2 or ht < 2:
        raise ValueError("recording region is empty")
    return ["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{wd}x{ht}", "-i", "desktop"]


class Recorder:
    def __init__(self, title, path, fps=30, region=None):
        self.title, self.path, self.fps, self.region = title, Path(path), fps, region
        self.proc = None

    def start(self):
        exe = ffmpeg()
        if not exe:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [exe, "-hide_banner", "-loglevel", "error", "-y", "-f", "gdigrab", "-framerate", str(self.fps),
               "-draw_mouse", "0", *source_args(self.title, self.region), "-c:v", "libx264", "-preset", "veryfast",
               "-crf", "26", "-pix_fmt", "yuv420p", str(self.path)]  # fmt: skip
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # fmt: skip
        time.sleep(0.5)
        return self.proc.poll() is None

    def stop(self, timeout=10):
        if not self.proc:
            return None
        try:
            self.proc.stdin.write(b"q")
            self.proc.stdin.flush()
            self.proc.wait(timeout=timeout)
        except Exception:
            self.proc.kill()
        err = self.proc.stderr.read().decode(errors="replace").strip() if self.proc.stderr else ""
        ok = self.path.exists() and self.path.stat().st_size > 0
        return {"path": str(self.path), "ok": ok, "bytes": self.path.stat().st_size if ok else 0, "error": err[-300:]}
