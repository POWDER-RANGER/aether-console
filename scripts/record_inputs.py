"""Record your own play as training data: every controller (or keyboard) input, in the bot's action names, beside
the game's frames.

    python scripts/record_inputs.py record --capture screen --overlay
    python scripts/record_inputs.py sync <episode folder>
    python scripts/record_inputs.py sync <episode folder> --obs-video run.mkv --obs-start-wall 1734200000.25 --fps 30

record  reads the pad (SDL first, so a DualSense works with or without Steam Input/DS4Windows; then XInput; then
        the keyboard keys of the game's profile), writes inputs.jsonl, and with --capture screen saves each new game
        picture to frames/ with frames.jsonl. --overlay lights the on-screen controller with your presses, so you can
        see the mapping work. Ctrl+C stops it.
sync    pairs every frame with the input held at that moment and writes dataset.jsonl.

Episodes go to %USERPROFILE%\\Aether-runs\\recordings by default, outside the repository: recordings are private.
Windows parts are UNVERIFIED until run on the MSI; the mapping and sync are covered by tests.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from aether.control.input_profile import load_input_profile  # noqa: E402
from aether.recording.pad_recorder import (  # noqa: E402
    ActionMapper,
    InputRecorder,
    SdlControllerSource,
    keyboard_mapping,
    read_jsonl,
    video_frame_times,
    write_dataset,
    write_meta,
)

DEFAULT_PROFILE = ROOT / "game-packs" / "mgs1" / "input-profile.json"


def open_source(kind: str, profile):
    """auto: SDL pad, then XInput pad, then keyboard. Returns (source, note)."""
    errors = []
    if kind in ("auto", "sdl"):
        try:
            src = SdlControllerSource()
            return src, f"pad via SDL: {src.name}"
        except Exception as err:  # pygame missing or no pad
            errors.append(f"SDL: {err}")
            if kind == "sdl":
                raise SystemExit(
                    "SDL pad unavailable (" + str(err) + "). Install pygame-ce or use --source xinput."
                ) from err
    if kind in ("auto", "xinput"):
        from aether.control.player import XInputSource, xinput_connected_slots

        slots = xinput_connected_slots()
        if slots:
            return XInputSource(slots[0]), f"pad via XInput slot {slots[0]}"
        errors.append("XInput: no pad")
        if kind == "xinput":
            raise SystemExit("no XInput pad found")
    from aether.control.player import KeyboardSource

    return KeyboardSource(keyboard_mapping(profile)), "keyboard (" + "; ".join(errors) + ")"


def capture_loop(folder: Path, process: str, stop: threading.Event, fps: int, clock) -> None:
    """Save each new game picture (exact repeats skipped) with its time. Windows only, UNVERIFIED."""
    import dxcam
    from PIL import Image

    from aether.capture.screen import find_window_rect
    from aether.perception.frame_buffer import same_picture

    region = find_window_rect(process)
    cam = dxcam.create(output_color="RGB")
    (folder / "frames").mkdir(exist_ok=True)
    last, idx, period = None, 0, 1.0 / fps
    with (folder / "frames.jsonl").open("a", encoding="utf-8") as fh:
        while not stop.is_set():
            tick = time.perf_counter()
            img = cam.grab(region=region)
            t = clock()
            if img is not None and not same_picture(img, last):
                last = img.copy()
                rel = f"frames/{idx:06d}.jpg"
                Image.fromarray(img).save(folder / rel, quality=90)
                fh.write(json.dumps({"idx": idx, "t_ns": t, "path": rel}) + "\n")
                idx += 1
            time.sleep(max(0.0, period - (time.perf_counter() - tick)))
    stop_cam = getattr(cam, "stop", None)
    if callable(stop_cam):
        stop_cam()


def cmd_record(a) -> int:
    profile = load_input_profile(a.profile)
    folder = Path(a.out or Path.home() / "Aether-runs" / "recordings" / time.strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=True)
    source, note = open_source(a.source, profile)
    write_meta(
        folder,
        game=profile.game,
        profile=str(Path(a.profile).resolve()),
        source=note,
        poll_hz=a.hz,
        capture=a.capture,
        process=a.process,
    )
    rec = InputRecorder(source, ActionMapper(profile), folder / "inputs.jsonl")
    stop = threading.Event()
    threads = []

    def poll():
        period = 1.0 / a.hz
        while not stop.is_set():
            tick = time.perf_counter()
            rec.poll()
            time.sleep(max(0.0, period - (time.perf_counter() - tick)))

    threads.append(threading.Thread(target=poll, daemon=True))
    if a.capture == "screen":
        threads.append(
            threading.Thread(
                target=capture_loop, args=(folder, a.process, stop, a.capture_fps, time.perf_counter_ns), daemon=True
            )
        )
    for t in threads:
        t.start()
    print(f"Recording to {folder}\nInput: {note}\nCtrl+C to stop.")
    started = time.monotonic()
    try:
        if a.overlay:
            run_overlay(rec, stop, a.seconds, started)
        else:
            while not stop.is_set() and (a.seconds is None or time.monotonic() - started < a.seconds):
                time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)
        rec.close()
    print(f'Stopped. {rec.samples} input lines. Next: python scripts/record_inputs.py sync "{folder}"')
    return 0


def run_overlay(rec, stop, seconds, started) -> None:
    """Lights the console's controller overlay with what you press, in the bot's action names."""
    import tkinter as tk

    from controller_overlay import ControllerOverlay

    root = tk.Tk()
    root.withdraw()
    overlay = ControllerOverlay(root, "dualsense")
    overlay.show(root.winfo_screenwidth() - overlay.WIDTH - 24, 24)

    def tick():
        if stop.is_set() or (seconds is not None and time.monotonic() - started >= seconds):
            root.destroy()
            return
        overlay.render(rec.frame, "You")
        root.after(33, tick)

    root.after(33, tick)
    root.mainloop()


def cmd_sync(a) -> int:
    folder = Path(a.folder)
    frames = None
    if a.obs_video:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        count = a.frames
        if count is None:
            import cv2

            cap = cv2.VideoCapture(str(a.obs_video))
            count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            cap.release()
        frames = video_frame_times(count, a.fps, a.obs_start_wall, meta)
        for f in frames:
            f["video"] = str(a.obs_video)
    n = write_dataset(folder, latency_ns=int(a.latency_ms * 1e6), frames=frames)
    held = sum(1 for r in read_jsonl(folder / "dataset.jsonl") if r["actions"])
    print(f"dataset.jsonl: {n} frames, {held} with an input held")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("record")
    r.add_argument("--profile", default=str(DEFAULT_PROFILE))
    r.add_argument("--out")
    r.add_argument("--source", choices=["auto", "sdl", "xinput", "keyboard"], default="auto")
    r.add_argument("--hz", type=int, default=120)
    r.add_argument("--capture", choices=["none", "screen"], default="none")
    r.add_argument("--process", default="mgsi.exe")
    r.add_argument("--capture-fps", type=int, default=60)
    r.add_argument("--overlay", action="store_true")
    r.add_argument("--seconds", type=float)
    s = sub.add_parser("sync")
    s.add_argument("folder")
    s.add_argument("--latency-ms", type=float, default=0.0)
    s.add_argument("--obs-video")
    s.add_argument("--obs-start-wall", type=float, help="wall-clock seconds of the video's first frame")
    s.add_argument("--fps", type=float, default=30.0)
    s.add_argument("--frames", type=int)
    a = p.parse_args(argv)
    if a.cmd == "sync" and a.obs_video and a.obs_start_wall is None:
        p.error("--obs-video needs --obs-start-wall")
    return cmd_record(a) if a.cmd == "record" else cmd_sync(a)


if __name__ == "__main__":
    raise SystemExit(main())
