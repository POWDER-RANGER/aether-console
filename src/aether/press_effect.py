"""E-11: press-to-confirmed-effect latency.

Measures the time from sending one controller press through the Governor to the first *new*
captured game frame whose pixels in a region of interest changed by more than the scene's own
frame-to-frame noise. If no change shows within the timeout, the press is released to neutral,
the bench waits, re-reads the baseline and retries (the "recover if it didn't land" path).

A game that renders at 30 fps while capture is polled faster returns the same frame several
times in a row; those repeats are counted as duplicate reads and never compared, so the
latency is bounded by when the game actually drew a new frame.

The measurement core (``measure_press_effect``) takes injected callables and a clock, so it is
tested without Windows, a pad or a game. The hardware path (``run_press_effect``) is
UNVERIFIED until run on the MSI:

    python -m aether.press_effect --process <exact-process-name> --button SOUTH --trials 20

Output goes through the Governor as PLAYER-sourced intents (the same authority padtest uses),
so the kill switch, STOP file and neutral-on-close all apply.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from aether.bench import _base_record, new_run_id, summarize_samples, write_evidence

Grab = Callable[[], "np.ndarray | None"]
Roi = tuple[float, float, float, float]  # normalized x0, y0, x1, y1

MAX_TRIALS = 50
MAX_HOLD_MS = 500.0


@dataclass
class TrialResult:
    outcome: str  # "landed" | "no_effect" | "stopped"
    attempts: int
    latency_ms: float | None  # press sent -> first changed new frame, for the attempt that landed
    change_score: float | None  # mean absolute difference (0-255) of the frame that crossed the threshold
    threshold: float
    baseline_noise: float  # largest frame-to-frame difference seen while nothing was pressed
    new_frames: int
    duplicate_reads: int
    none_reads: int
    attempt_latencies_ms: list[float | None] = field(default_factory=list)


def _crop(image: np.ndarray, roi: Roi | None) -> np.ndarray:
    if roi is None:
        return image
    height, width = image.shape[:2]
    x0, y0, x1, y1 = roi
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        raise ValueError("roi must be normalized x0,y0,x1,y1 with x0<x1 and y0<y1 inside [0, 1]")
    return image[int(y0 * height) : max(int(y1 * height), int(y0 * height) + 1),
                 int(x0 * width) : max(int(x1 * width), int(x0 * width) + 1)]  # fmt: skip


def reduce_frame(image: np.ndarray, roi: Roi | None = None, step: int = 4) -> np.ndarray:
    """Region of interest, subsampled and converted to grey. Cheap enough to run on every read."""
    region = _crop(np.asarray(image), roi)[::step, ::step]
    if region.ndim == 3:
        region = region[..., :3].mean(axis=2)
    return region.astype(np.float32)


def signature(reduced: np.ndarray) -> bytes:
    return hashlib.blake2b(reduced.tobytes(), digest_size=16).digest()


def change_score(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


class _Reader:
    """Wraps grab(): drops None reads and repeats of the last frame, counting both."""

    def __init__(self, grab: Grab, roi: Roi | None, clock: Callable[[], float]):
        self.grab, self.roi, self.clock = grab, roi, clock
        self.last_sig: bytes | None = None
        self.last_reduced: np.ndarray | None = None  # latest frame seen, new or repeated
        self.new_frames = self.duplicate_reads = self.none_reads = 0

    def next_new(self) -> tuple[float, np.ndarray] | None:
        image = self.grab()
        stamp = self.clock()
        if image is None:
            self.none_reads += 1
            return None
        reduced = reduce_frame(image, self.roi)
        self.last_reduced = reduced
        sig = signature(reduced)
        if sig == self.last_sig:
            self.duplicate_reads += 1
            return None
        self.last_sig = sig
        self.new_frames += 1
        return stamp, reduced


def measure_press_effect(
    grab: Grab,
    press: Callable[[], None],
    release: Callable[[], None],
    *,
    roi: Roi | None = None,
    timeout_s: float = 0.5,
    baseline_s: float = 0.4,
    abs_threshold: float = 6.0,
    noise_factor: float = 3.0,
    retries: int = 1,
    recovery_s: float = 0.3,
    poll_s: float = 0.001,
    clock: Callable[[], float] = time.perf_counter,
    sleep: Callable[[float], None] = time.sleep,
    stopped: Callable[[], bool] = lambda: False,
) -> TrialResult:
    if timeout_s <= 0 or baseline_s <= 0 or retries < 0:
        raise ValueError("timeout_s and baseline_s must be positive and retries non-negative")
    reader = _Reader(grab, roi, clock)

    def baseline() -> tuple[np.ndarray | None, float]:
        ref, noise = None, 0.0
        end = clock() + baseline_s
        while clock() < end:
            got = reader.next_new()
            if got is None:
                sleep(poll_s)
                continue
            if ref is not None:
                noise = max(noise, change_score(got[1], ref))
            ref = got[1]
        # A still scene repeats one frame, so no read counts as new: the reference is that frame.
        return reader.last_reduced, noise

    ref, noise = baseline()
    threshold = max(abs_threshold, noise * noise_factor)
    latencies: list[float | None] = []

    def result(outcome: str, latency: float | None, score: float | None) -> TrialResult:
        return TrialResult(outcome, len(latencies), latency, score, threshold, noise,
                           reader.new_frames, reader.duplicate_reads, reader.none_reads, latencies)  # fmt: skip

    for _attempt in range(retries + 1):
        if stopped():
            release()
            return result("stopped", None, None)
        if ref is None:  # no frame yet: try once more to get one before pressing
            ref, more_noise = baseline()
            noise = max(noise, more_noise)
            threshold = max(abs_threshold, noise * noise_factor)
            if ref is None:
                latencies.append(None)
                continue
        sent = clock()
        press()
        try:
            while clock() - sent < timeout_s:
                if stopped():
                    latencies.append(None)
                    return result("stopped", None, None)
                got = reader.next_new()
                if got is None:
                    sleep(poll_s)
                    continue
                score = change_score(got[1], ref)
                if score > threshold:
                    latency = (got[0] - sent) * 1000.0
                    latencies.append(latency)
                    return result("landed", latency, score)
        finally:
            release()
        latencies.append(None)
        sleep(recovery_s)  # let any late effect play out, then take a fresh reference
        ref, more_noise = baseline()
        noise = max(noise, more_noise)
        threshold = max(abs_threshold, noise * noise_factor)
    return result("no_effect", None, None)


def summarize_trials(trials: list[TrialResult]) -> dict[str, Any]:
    landed = [t.latency_ms for t in trials if t.outcome == "landed" and t.latency_ms is not None]
    first_try = [t for t in trials if t.outcome == "landed" and t.attempts == 1]
    reads = sum(t.new_frames + t.duplicate_reads for t in trials)
    return {
        "trials": len(trials),
        "landed": len(landed),
        "landed_first_attempt": len(first_try),
        "no_effect": sum(t.outcome == "no_effect" for t in trials),
        "stopped": sum(t.outcome == "stopped" for t in trials),
        "latency_ms": summarize_samples(landed),
        "duplicate_read_share": (sum(t.duplicate_reads for t in trials) / reads) if reads else None,
    }


# ---------------------------------------------------------------------------- hardware path (MSI)
def run_press_effect(
    process: str,
    button: str,
    trials: int = 20,
    hold_ms: float = 100.0,
    between_s: float = 1.5,
    roi: Roi | None = None,
    timeout_s: float = 0.5,
    retries: int = 1,
    backend: str = "dxgi",
    root: str | Path = "evidence",
    config: str | None = None,
    profile: str | None = None,
) -> dict:
    """UNVERIFIED until run on the MSI with the game window visible and a virtual pad output."""
    from aether.control.intent import BUTTONS, GamepadFrame, IntentPacket, Source

    if button not in BUTTONS:
        raise ValueError(f"unknown button {button!r}; one of {sorted(BUTTONS)}")
    if not 1 <= trials <= MAX_TRIALS:
        raise ValueError(f"trials must be 1..{MAX_TRIALS}")
    if not 0 < hold_ms <= MAX_HOLD_MS:
        raise ValueError(f"hold_ms must be in (0, {MAX_HOLD_MS}]")

    import dxcam

    from aether.capture.screen import find_window_rect
    from aether.control.adapters import make_adapter
    from aether.control.governor import Governor
    from aether.control.intent_log import IntentLog, load_or_create_log_key
    from aether.control.motor import MotorModel
    from aether.control.policy import GovernorConfig
    from aether.control.safety import KillSwitch
    from aether.control.settings import load_settings

    settings = load_settings(config, profile)
    if settings.output not in ("x360", "ds4"):
        raise ValueError("press-effect needs a virtual pad output (x360 or ds4)")
    region = find_window_rect(process)
    camera = dxcam.create(output_color="RGB", backend=backend)
    adapter = make_adapter(settings.output, invert_y=settings.invert_y)
    run_id = new_run_id()
    log = IntentLog(Path(settings.log_dir) / f"press-effect-{run_id}.jsonl")
    kill = KillSwitch(settings.stop_file)
    kill.start_hotkeys()
    gov = Governor(GovernorConfig(require_focus=False), MotorModel(settings.motor), adapter, log, kill,
                   lambda: True, seal_key=load_or_create_log_key(),
                   session_info={"purpose": "E-11 press-effect", "process": process, "button": button})  # fmt: skip
    period = 1.0 / 120.0
    state = {"seq": 0, "next_tick": time.perf_counter()}
    frame_dt = 1000.0 / 60.0
    hold_frames = max(1, round(hold_ms / frame_dt))

    def pump() -> None:  # one thread does Governor work, as in padtest
        now = time.perf_counter()
        while now >= state["next_tick"]:
            gov.tick()
            state["next_tick"] += period

    def send(frames: tuple, note: str) -> None:
        state["seq"] += 1
        packet = IntentPacket(seq=state["seq"], source=Source.PLAYER, created_at=time.monotonic(), ttl_ms=200,
                              frames=frames, frame_dt_ms=frame_dt, note=note)  # fmt: skip
        gov.handle("intent", packet.to_dict())
        pump()

    def grab():
        pump()
        return camera.grab(region=region)

    def wait(seconds: float) -> None:  # keeps the Governor ticking while the bench waits
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            pump()
            time.sleep(min(left, period / 2))

    pressed = GamepadFrame(buttons=frozenset({button}))
    results: list[TrialResult] = []
    try:
        for index in range(trials):
            if kill.tripped:
                break
            results.append(
                measure_press_effect(
                    grab,
                    lambda: send((pressed,) * hold_frames + (GamepadFrame.neutral(),), f"E-11 press {button}"),
                    lambda: send((GamepadFrame.neutral(),), "E-11 release"),
                    roi=roi,
                    timeout_s=timeout_s,
                    retries=retries,
                    sleep=wait,
                    stopped=lambda: kill.tripped,
                )  # fmt: skip
            )
            wait(between_s)
            print(f"trial {index + 1}: {results[-1].outcome} {results[-1].latency_ms}")
    finally:
        stop = getattr(camera, "stop", None)
        if callable(stop):
            stop()
        gov.close()
    record = _base_record("E-11 press-effect", run_id)
    record.update(
        {
            "process": process,
            "button": button,
            "hold_ms": hold_ms,
            "roi": roi,
            "timeout_s": timeout_s,
            "retries": retries,
            "backend": backend,
            "output": settings.output,
            "intent_log": str(log.path),
            "kill_switch_tripped": kill.tripped,
            "summary": summarize_trials(results),
            "raw_samples": [asdict(t) for t in results],
        }
    )
    record["evidence_path"] = str(write_evidence("E-11", run_id, record, root))
    return record


def _parse_roi(text: str | None) -> Roi | None:
    if not text:
        return None
    parts = [float(x) for x in text.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("--roi needs x0,y0,x1,y1")
    return parts[0], parts[1], parts[2], parts[3]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m aether.press_effect", description=__doc__.split("\n\n")[0])
    ap.add_argument("--process", required=True, help="exact process name of the game window")
    ap.add_argument("--button", required=True, help="button to press, e.g. SOUTH")
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--hold-ms", type=float, default=100.0)
    ap.add_argument("--between", type=float, default=1.5, help="seconds between trials")
    ap.add_argument("--roi", type=_parse_roi, default=None, help="normalized x0,y0,x1,y1 where the effect shows")
    ap.add_argument("--timeout", type=float, default=0.5)
    ap.add_argument("--retries", type=int, default=1)
    ap.add_argument("--backend", choices=["dxgi", "winrt"], default="dxgi")
    ap.add_argument("--evidence-root", default="evidence")
    ap.add_argument("--config")
    ap.add_argument("--profile")
    a = ap.parse_args(argv)
    record = run_press_effect(a.process, a.button, a.trials, a.hold_ms, a.between, a.roi, a.timeout, a.retries,
                              a.backend, a.evidence_root, a.config, a.profile)  # fmt: skip
    print(json.dumps(record["summary"], indent=2))
    print(f"Evidence: {record['evidence_path']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
