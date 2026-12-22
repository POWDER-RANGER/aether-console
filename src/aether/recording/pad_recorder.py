"""Record the player's own controller (or keyboard) as training data in the agent's action space.

Each sample is a GamepadFrame, the same type the companion sends to the Governor, so a recorded run and a bot run
describe actions with the same names (DPAD_UP, SOUTH, LX+ ...). The game's input profile then says which keys those
actions become in the game, and which actions the game does not receive at all.

Sources, best first for a DualSense:
  SdlControllerSource  SDL2 GameController through pygame-ce: DualSense, DualShock and Xbox pads alike, with or
                       without Steam Input or DS4Windows (Windows behaviour UNVERIFIED until run on the MSI)
  XInputSource         aether.control.player: Xbox pads, or a DualSense that Steam Input/DS4Windows shows as one
  keyboard             aether.control.player.KeyboardSource built from the profile, for keyboard play

Files written to an episode folder (outside the repository):
  meta.json      game, profile path, source, clock pair (t_ns, wall) taken together at start
  inputs.jsonl   one line per change of input, plus one per second while held: t_ns, frame, actions, keys
  frames.jsonl   one line per new game picture: idx, t_ns, path (written by the capture side)
  dataset.jsonl  made by sync(): one line per frame with the input held at that frame
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from aether.control.input_profile import InputProfile
from aether.control.intent import GamepadFrame

SCHEMA = "aether.pad_recording.v1"

# SDL GameController names are positional (Xbox letters), so a DualSense Cross reads as "a" = SOUTH.
SDL_BUTTONS = {
    "a": "SOUTH",
    "b": "EAST",
    "x": "WEST",
    "y": "NORTH",
    "back": "BACK",
    "guide": "GUIDE",
    "start": "START",
    "leftstick": "LEFT_THUMB",
    "rightstick": "RIGHT_THUMB",
    "leftshoulder": "LEFT_SHOULDER",
    "rightshoulder": "RIGHT_SHOULDER",
    "dpup": "DPAD_UP",
    "dpdown": "DPAD_DOWN",
    "dpleft": "DPAD_LEFT",
    "dpright": "DPAD_RIGHT",
}
SDL_AXIS_MAX = 32767
STICK_DEADZONE = 0.24  # about XInput's left-stick default (7849 / 32767)
TRIGGER_THRESHOLD = 30 / 255


def _axis(v: int, deadzone: float) -> float:
    x = max(-1.0, min(1.0, v / SDL_AXIS_MAX))
    return 0.0 if abs(x) <= deadzone else x


def sdl_state_to_frame(buttons: dict[str, bool], axes: dict[str, int]) -> GamepadFrame:
    """SDL GameController state -> GamepadFrame. SDL's +y is down; GamepadFrame's +y is up."""
    names = frozenset(SDL_BUTTONS[n] for n, down in buttons.items() if down and n in SDL_BUTTONS)

    def trig(v: int) -> float:
        x = max(0.0, min(1.0, v / SDL_AXIS_MAX))
        return 0.0 if x <= TRIGGER_THRESHOLD else x

    return GamepadFrame(
        _axis(axes.get("leftx", 0), STICK_DEADZONE),
        -_axis(axes.get("lefty", 0), STICK_DEADZONE),
        _axis(axes.get("rightx", 0), STICK_DEADZONE),
        -_axis(axes.get("righty", 0), STICK_DEADZONE),
        trig(axes.get("lefttrigger", 0)),
        trig(axes.get("righttrigger", 0)),
        names,
    )


class SdlControllerSource:
    """First SDL GameController (pygame-ce). Windows behaviour UNVERIFIED until run on the MSI."""

    def __init__(self, index: int = 0):
        import pygame
        from pygame._sdl2 import controller

        pygame.init()
        controller.init()
        if controller.get_count() <= index:
            raise RuntimeError("no game controller found by SDL; connect the pad first")
        self._pygame = pygame
        self._pad = controller.Controller(index)
        self.name = f"sdl-{self._pad.name}"
        self._buttons = {n: getattr(pygame, f"CONTROLLER_BUTTON_{n.upper()}") for n in SDL_BUTTONS}
        self._axes = {
            n: getattr(pygame, f"CONTROLLER_AXIS_{n.upper()}")
            for n in ("leftx", "lefty", "rightx", "righty", "triggerleft", "triggerright")
        }

    def read(self) -> GamepadFrame | None:
        self._pygame.event.pump()
        if not self._pad.attached():
            return None
        buttons = {n: bool(self._pad.get_button(c)) for n, c in self._buttons.items()}
        raw = {n: int(self._pad.get_axis(c)) for n, c in self._axes.items()}
        raw["lefttrigger"] = raw.pop("triggerleft")
        raw["righttrigger"] = raw.pop("triggerright")
        return sdl_state_to_frame(buttons, raw)


def keyboard_mapping(profile: InputProfile) -> dict[str, str]:
    """Profile (action -> key) turned around (key -> action) for recording keyboard play. When two actions share a
    key (DPAD_UP and LY+ both send UP), the button wins, so a key press is recorded once, as the D-pad."""
    out: dict[str, str] = {}
    for b in profile.bindings:
        if b.key.startswith("MOUSE"):
            continue
        prev = out.get(b.key)
        if prev is None or (prev[:2] in ("LX", "LY", "RX", "RY") and len(prev) == 3):
            out[b.key] = b.target
    return out


@dataclass(frozen=True)
class MappedAction:
    actions: tuple[str, ...]  # what the player did, in the agent's action names
    keys: tuple[str, ...]  # what the game receives through the profile
    unmapped: tuple[str, ...]  # actions the profile does not send to the game


class ActionMapper:
    """GamepadFrame -> the profile's actions and keys. Sticks count as a direction past the profile threshold, the
    same rule the keyboard adapter uses when the companion plays."""

    def __init__(self, profile: InputProfile):
        self.threshold = profile.threshold
        self.keys = {b.target: b.key for b in profile.bindings}

    def actions(self, f: GamepadFrame) -> tuple[str, ...]:
        out = set(f.buttons)
        t = self.threshold
        for name, v in (("LX", f.lx), ("LY", f.ly), ("RX", f.rx), ("RY", f.ry)):
            if v >= t:
                out.add(name + "+")
            elif v <= -t:
                out.add(name + "-")
        if f.lt >= t:
            out.add("LT")
        if f.rt >= t:
            out.add("RT")
        return tuple(sorted(out))

    def map(self, f: GamepadFrame) -> MappedAction:
        acts = self.actions(f)
        keys = sorted({self.keys[a] for a in acts if a in self.keys})
        return MappedAction(acts, tuple(keys), tuple(a for a in acts if a not in self.keys))


class InputRecorder:
    """Polls a source and writes inputs.jsonl. Writes on every change and once a second while nothing changes, so a
    reader can tell a held button from a lost source. A source that returns None is logged as disconnected."""

    def __init__(
        self,
        source,
        mapper: ActionMapper,
        out: Path,
        clock: Callable[[], int] = time.perf_counter_ns,
        heartbeat_ns: int = 1_000_000_000,
    ):
        self.source, self.mapper, self.clock, self.heartbeat_ns = source, mapper, clock, heartbeat_ns
        self.path = Path(out)
        self._fh = self.path.open("a", encoding="utf-8")
        self._last: GamepadFrame | None | str = "start"
        self._last_t = 0
        self.samples = 0
        self.frame = GamepadFrame.neutral()

    def poll(self) -> GamepadFrame | None:
        t = self.clock()
        f = self.source.read()
        if f == self._last and t - self._last_t < self.heartbeat_ns:
            return f
        if f is None:
            rec = {"t_ns": t, "connected": False}
            self.frame = GamepadFrame.neutral()
        else:
            m = self.mapper.map(f)
            rec = {
                "t_ns": t,
                "connected": True,
                "frame": f.to_dict(),
                "actions": list(m.actions),
                "keys": list(m.keys),
                "unmapped": list(m.unmapped),
            }
            self.frame = f
        self._fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self._last, self._last_t = f, t
        self.samples += 1
        return f

    def close(self) -> None:
        self._fh.close()


def write_meta(folder: Path, **fields) -> dict:
    """Clock pair taken back to back, so wall-clock times from another program (OBS) can be placed on t_ns."""
    t_ns, wall = time.perf_counter_ns(), time.time()
    meta = {"schema": SCHEMA, "t_ns": t_ns, "wall": wall, **fields}
    (Path(folder) / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def read_jsonl(path: Path) -> Iterator[dict]:
    with Path(path).open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                yield json.loads(line)


def video_frame_times(count: int, fps: float, video_start_wall: float, meta: dict) -> list[dict]:
    """Frames of a video recorded by another program (OBS), placed on the recorder's clock. video_start_wall is
    when the video's first frame was captured, in wall-clock seconds. Accuracy is that program's start time, about
    one frame; UNVERIFIED with OBS until run on the MSI."""
    if fps <= 0:
        raise ValueError("fps must be positive")
    base = meta["t_ns"] + int(round((video_start_wall - meta["wall"]) * 1e9))
    return [{"idx": i, "t_ns": base + int(round(i * 1e9 / fps))} for i in range(count)]


def sync(inputs: Iterable[dict], frames: Iterable[dict], latency_ns: int = 0) -> Iterator[dict]:
    """Pair each frame with the input held when it was captured: the last sample at or before t_ns - latency_ns.
    latency_ns shifts inputs earlier when a game shows a press a few frames late (default 0, to be measured).
    Frames before the first sample, or while the pad was disconnected, get action None."""
    samples = sorted((s for s in inputs if "t_ns" in s), key=lambda s: s["t_ns"])
    i, cur = 0, None
    for fr in sorted(frames, key=lambda f: f["t_ns"]):
        t = fr["t_ns"] - latency_ns
        while i < len(samples) and samples[i]["t_ns"] <= t:
            cur = samples[i]
            i += 1
        row = {"idx": fr["idx"], "t_ns": fr["t_ns"]}
        if "path" in fr:
            row["path"] = fr["path"]
        if cur is None or not cur.get("connected", False):
            row.update(action=None, actions=[], keys=[])
        else:
            row.update(action=cur["frame"], actions=cur["actions"], keys=cur["keys"], input_t_ns=cur["t_ns"])
        yield row


def write_dataset(folder: Path, latency_ns: int = 0, frames: list[dict] | None = None) -> int:
    folder = Path(folder)
    frames = frames if frames is not None else list(read_jsonl(folder / "frames.jsonl"))
    n = 0
    with (folder / "dataset.jsonl").open("w", encoding="utf-8") as fh:
        for row in sync(read_jsonl(folder / "inputs.jsonl"), frames, latency_ns):
            fh.write(json.dumps(row, separators=(",", ":")) + "\n")
            n += 1
    return n
