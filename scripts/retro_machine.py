"""One running Game Boy game with a Game Genie bolted on: cheats, twists, rewind, save states and honest results.

PyBoy (LGPL-3.0) does the emulation. This module never draws, plays sound or reads a controller, so everything
in it runs the same way in a test. retro_play.py puts it in a window.

An attempt at a level is "clean" only when nothing helped: no cheat, twist, rewind, save state or changed speed since
the attempt began. Every result says who drove (player, ai or both) and lists what helped.
"""

from __future__ import annotations

import io
import json
import random
import re
import zlib
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from aether.control.intent import GamepadFrame

FPS = 4194304 / 70224  # the Game Boy's own frame rate, about 59.73
REWIND_EVERY, REWIND_KEEP = 6, 600  # one snapshot every 6 frames, about a minute of them
STICK = 0.5
STATE_MAGIC = b"AETHER-RETRO-1\n"

# Works on any game, because none of them touches the game's memory.
TWISTS = {
    "mirror": "Mirror world",
    "flip": "Upside down",
    "swap": "Reversed controls",
    "slow": "Slow motion",
    "turbo": "Double speed",
    "copper": "Ranger copper",
    "night": "Night vision",
    "chaos": "Chaos mode",
}
LOOKS = ("copper", "night")
GRADIENTS = {
    "copper": np.array([[21, 8, 9], [110, 48, 44], [217, 145, 120], [246, 226, 205]], np.float32),
    "night": np.array([[2, 10, 4], [8, 70, 28], [40, 170, 70], [190, 255, 190]], np.float32),
}
CHAOS_PICKS = ("mirror", "flip", "swap", "slow", "turbo", "copper", "night")
CHAOS_ON, CHAOS_OFF = 8.0, 5.0  # seconds a surprise lasts, and the rest between two


@dataclass(frozen=True)
class RomPatch:
    address: int
    value: int
    expect: int | None  # patch only where the original byte is this one


def game_genie(code: str) -> RomPatch:
    """ABC-DEF-GHI as Pan Docs describes it: AB new byte, FCDE address xor F000, GI old byte rotated and xored."""
    digits = code.replace("-", "").strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{6}([0-9A-Fa-f]{3})?", digits):
        raise ValueError(f"{code!r} is not a Game Genie code (ABC-DEF or ABC-DEF-GHI)")
    n = [int(x, 16) for x in digits]
    address = (n[5] ^ 0xF) << 12 | n[2] << 8 | n[3] << 4 | n[4]
    if address > 0x7FFF:
        raise ValueError(f"{code!r} points outside the cartridge")
    expect = None
    if len(n) == 9:
        packed = n[6] << 4 | n[8]
        expect = ((packed >> 2) | (packed << 6) & 0xFF) ^ 0xBA
    return RomPatch(address, n[0] << 4 | n[1], expect)


def game_shark(code: str) -> tuple[int, int]:
    """01VVLLHH: keep VV at address HHLL. Returns (address, value)."""
    digits = code.strip()
    if not re.fullmatch(r"[0-9A-Fa-f]{8}", digits):
        raise ValueError(f"{code!r} is not a GameShark code (eight digits)")
    raw = bytes.fromhex(digits)
    address = raw[3] << 8 | raw[2]
    if not 0xA000 <= address <= 0xDFFF:
        raise ValueError(f"{code!r} points outside the game's memory")
    return address, raw[1]


@dataclass
class Cheat:
    id: str
    label: str
    hold: dict[int, int] = field(default_factory=dict)  # address -> value, written before every frame
    patches: tuple[RomPatch, ...] = ()
    on: bool = False
    undo: list = field(default_factory=list)  # (bank, address, original byte) while a patch is in

    @staticmethod
    def from_dict(d: dict) -> Cheat:
        hold = {int(a, 16): int(v) for a, v in d.get("hold", {}).items()}
        hold.update(game_shark(code) for code in d.get("shark", ()))
        patches = tuple(game_genie(code) for code in d.get("genie", ()))
        if not hold and not patches:
            raise ValueError(f"cheat {d.get('id')!r} does nothing")
        return Cheat(d["id"], d["label"], hold, patches)


def own_codes(text: str) -> tuple[list[Cheat], list[str]]:
    """The player's codes, one per line: name = code, code. Returns (cheats, lines that could not be read)."""
    cheats, bad = [], []
    for number, line in enumerate(text.splitlines(), 1):
        line = line.partition("#")[0].strip()
        if not line:
            continue
        name, _, codes = line.rpartition("=")
        try:
            parts = [c.strip() for c in codes.split(",") if c.strip()]
            shark = [c for c in parts if re.fullmatch(r"[0-9A-Fa-f]{8}", c)]
            genie = [c for c in parts if c not in shark]
            entry = {"id": f"own-{number}", "label": name.strip() or parts[0], "shark": shark, "genie": genie}
            cheats.append(Cheat.from_dict(entry))
        except (ValueError, IndexError) as err:
            bad.append(f"line {number}: {err}")
    return cheats, bad


@dataclass(frozen=True)
class Result:
    outcome: str  # "passed" or "failed"
    level: int
    by: str  # "player", "ai" or "both"
    clean: bool
    helped: tuple[str, ...]
    seconds: float  # game time

    def line(self, name="level") -> str:
        who = {"player": "You", "ai": "The AI player", "both": "You and the AI player"}[self.by]
        did = "passed" if self.outcome == "passed" else "did not pass"
        how = "clean" if self.clean else "with help: " + ", ".join(self.helped)
        return f"{who} {did} {name} {self.level} in {self.seconds:.0f} s, {how}."


class LevelWatch:
    """Reads the game's own level or result byte. The spec is part of the game's shelf entry.

    {"watch": addr, "rises": true, "levels": n}        the level number goes up: passed
    {"watch": addr, "passed": v, "failed": w, "level": addr2}   the result byte becomes v or w
    """

    def __init__(self, spec: dict | None):
        self.spec = spec or {}
        self.address = int(self.spec["watch"], 16) if spec else None
        self.last = None

    def resync(self, memory):
        self.last = memory[self.address] if self.address is not None else None

    def look(self, memory):
        """("passed" | "failed" | "new", level) when something happened, else None."""
        if self.address is None:
            return None
        now, before = memory[self.address], self.last
        self.last = now
        if before is None or now == before:
            return None
        only = self.spec.get("only")
        if only and memory[int(only[0], 16)] != only[1]:  # the same byte means something else in the menus
            return None
        base = self.spec.get("first", 1)
        if self.spec.get("rises"):
            if now == before + 1 and now <= self.spec["levels"]:
                return "passed", before + base
            return "new", now + base
        level = memory[int(self.spec["level"], 16)]
        if now == self.spec.get("passed"):
            return "passed", level
        if now == self.spec.get("failed"):
            return "failed", level
        return "new", level


def directions(frame: GamepadFrame) -> set[str]:
    keys = {name for button, name in _DPAD if button in frame.buttons}
    if abs(frame.lx) > STICK:
        keys.add("right" if frame.lx > 0 else "left")
    if abs(frame.ly) > STICK:
        keys.add("up" if frame.ly > 0 else "down")
    return keys


_DPAD = (("DPAD_UP", "up"), ("DPAD_DOWN", "down"), ("DPAD_LEFT", "left"), ("DPAD_RIGHT", "right"))
_KEYS = (("SOUTH", "a"), ("EAST", "b"), ("WEST", "b"), ("START", "start"), ("BACK", "select"))
MENU_KEYS = {"start", "select"}
_OPPOSITE = {"left": "right", "right": "left", "up": "down", "down": "up"}


def game_keys(frame: GamepadFrame) -> set[str]:
    keys = directions(frame) | {name for button, name in _KEYS if button in frame.buttons}
    for a, b in (("left", "right"), ("up", "down")):  # impossible on a real pad
        if a in keys and b in keys:
            keys -= {a, b}
    return keys


class Machine:
    def __init__(self, rom: bytes, game: dict | None = None, codes="", battery: Path | None = None, seed=None):
        from pyboy import PyBoy  # optional extra; the console runs without it

        self.game = game or {}
        self.battery = Path(battery) if battery else None
        saved = io.BytesIO(self.battery.read_bytes()) if self.battery and self.battery.is_file() else None
        self.boy = PyBoy(io.BytesIO(rom), ram_file=saved, window="null", log_level="ERROR", sound_volume=100)
        self.boy.set_emulation_speed(0)  # the window keeps the time
        self.memory = self.boy.memory
        self.banks = max(2, len(rom) // 0x4000)
        self.checksum = zlib.crc32(rom)
        self.cheats = {c.id: c for c in map(Cheat.from_dict, self.game.get("cheats", ()))}
        mine, self.bad_codes = own_codes(codes)
        self.cheats.update((c.id, c) for c in mine)
        self.twists: set[str] = set()
        self.surprise: str | None = None
        self._chaos_at = 0.0
        self.rng = random.Random(seed)
        self.watch = LevelWatch(self.game.get("goal"))
        self.results: list[Result] = []
        self.helped: set[str] = set()
        self.drivers: set[str] = set()
        self.frames = self.attempt_from = 0
        self.held: set[str] = set()
        self.keep_past = True  # off for long unattended measurements
        self._past: deque[bytes] = deque(maxlen=REWIND_KEEP)
        self._beat = 0
        self.sound = b""

    # -- switches ----------------------------------------------------------
    def set_cheat(self, cheat_id: str, on: bool) -> None:
        cheat = self.cheats[cheat_id]
        if cheat.on == on:
            return
        cheat.on = on
        if on:
            self._patch(cheat)
            self.helped.add(cheat.label)
        else:
            self._unpatch(cheat)

    def _patch(self, cheat: Cheat) -> None:
        for p in cheat.patches:
            banks = (0,) if p.address < 0x4000 else range(1, self.banks)
            for bank in banks:
                original = self.memory[bank, p.address]
                if p.expect is None or original == p.expect:
                    cheat.undo.append((bank, p.address, original))
                    self.memory[bank, p.address] = p.value

    def _unpatch(self, cheat: Cheat) -> None:
        for bank, address, original in reversed(cheat.undo):
            self.memory[bank, address] = original
        cheat.undo.clear()

    def set_twist(self, name: str, on: bool) -> None:
        if name not in TWISTS:
            raise KeyError(name)
        if not on:
            self.twists.discard(name)
            if name == "chaos":
                self.surprise = None
            return
        for group in (LOOKS, ("slow", "turbo")):  # one look and one speed at a time
            if name in group:
                self.twists -= set(group)
        self.twists.add(name)
        if name == "chaos":
            self._chaos_at = self.frames / FPS + 1.0
        elif name not in LOOKS:
            self.helped.add(TWISTS[name])

    def active(self) -> set[str]:
        return (self.twists | {self.surprise}) - {None, "chaos"}

    def _chaos(self) -> None:
        now = self.frames / FPS
        if "chaos" not in self.twists or now < self._chaos_at:
            return
        if self.surprise:
            self.surprise, self._chaos_at = None, now + CHAOS_OFF
        else:
            self.surprise = self.rng.choice([t for t in CHAOS_PICKS if t not in self.twists])
            self._chaos_at = now + CHAOS_ON

    # -- running -----------------------------------------------------------
    def advance(self, pad: GamepadFrame, driver="player", rewind=False, fast=False) -> None:
        """One display frame. Slow motion runs the game every other one; double speed runs it twice."""
        self.sound = b""
        self._beat += 1
        if rewind:
            self._step_back()
            return
        self._chaos()
        active = self.active()
        if "slow" in active and not fast and self._beat % 2:
            return
        for _ in range(4 if fast else 2 if "turbo" in active else 1):
            self._frame(pad, driver, active)
        if fast:
            self.helped.add("fast forward")

    def _frame(self, pad: GamepadFrame, driver: str, active: set[str]) -> None:
        if self.keep_past and self.frames % REWIND_EVERY == 0:
            self._past.append(self._snapshot())
        want = game_keys(pad)
        if "swap" in active:
            want = {_OPPOSITE.get(key, key) for key in want}
        for key in self.held - want:
            self.boy.button_release(key)
        for key in want - self.held:
            self.boy.button_press(key)
        self.held = want
        for cheat in self.cheats.values():
            if cheat.on:
                self.helped.add(cheat.label)
                for address, value in cheat.hold.items():
                    self.memory[address] = value
        if "chaos" in self.twists:
            self.helped.add(TWISTS["chaos"])
        self.helped.update(TWISTS[t] for t in active if t not in LOOKS)
        self.boy.tick(1, True, True)
        self.frames += 1
        self.sound += self.boy.sound.ndarray.tobytes()
        if want - MENU_KEYS:  # only somebody who played took part; START alone is the menu or a pause
            self.drivers.add(driver)
        happened = self.watch.look(self.memory)
        if happened:
            self._settle(*happened)

    def _settle(self, what: str, level: int) -> None:
        if what != "new":
            by = "both" if len(self.drivers) > 1 else next(iter(self.drivers), "player")
            seconds = (self.frames - self.attempt_from) / FPS
            helped = tuple(sorted(self.helped))
            self.results.append(Result(what, level, by, not helped, helped, seconds))
        self.helped, self.drivers, self.attempt_from = set(), set(), self.frames

    def picture(self) -> np.ndarray:
        """The game's 144 x 160 RGB picture with the twists that only change how it looks."""
        rgb = self.boy.screen.ndarray[:, :, :3]
        active = self.active()
        for look in LOOKS:
            if look in active:
                level = rgb.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32) / 255 * 3
                low = np.clip(level.astype(int), 0, 2)
                part = (level - low)[..., None]
                ramp = GRADIENTS[look]
                rgb = (ramp[low] * (1 - part) + ramp[low + 1] * part).astype(np.uint8)
        if "mirror" in active:
            rgb = rgb[:, ::-1]
        if "flip" in active:
            rgb = rgb[::-1]
        return np.ascontiguousarray(rgb)

    # -- time travel -------------------------------------------------------
    def _snapshot(self) -> bytes:
        out = io.BytesIO()
        self.boy.save_state(out)
        return zlib.compress(out.getvalue(), 1)

    def _restore(self, blob: bytes) -> None:
        self.boy.load_state(io.BytesIO(zlib.decompress(blob)))
        for key in ("a", "b", "start", "select", "up", "down", "left", "right"):  # the state holds old buttons
            self.boy.button_release(key)
        self.held = set()
        self.watch.resync(self.memory)

    def _step_back(self) -> None:
        if self._beat % 2 == 0 or not self._past:  # three times the speed the game was played at
            return
        self._restore(self._past.pop() if len(self._past) > 1 else self._past[0])
        self.boy.tick(1, True, False)
        self.helped.add("rewind")

    def save_state(self) -> bytes:
        head = {"rom": self.checksum, "helped": sorted(self.helped), "drivers": sorted(self.drivers)}
        return STATE_MAGIC + json.dumps(head).encode() + b"\n" + self._snapshot()

    def load_state(self, data: bytes) -> None:
        magic, head, blob = data.split(b"\n", 2)
        head = json.loads(head)
        if magic + b"\n" != STATE_MAGIC or head["rom"] != self.checksum:
            raise ValueError("this save state belongs to another game")
        self._restore(blob)
        self.boy.tick(1, True, False)
        self.helped |= set(head["helped"]) | {"save state"}
        self.drivers |= set(head["drivers"])

    def close(self) -> None:
        for cheat in self.cheats.values():
            self._unpatch(cheat)
        out = io.BytesIO()
        self.boy.stop(save=True, ram_file=out, rtc_file=io.BytesIO())
        if self.battery and out.getvalue():
            self.battery.parent.mkdir(parents=True, exist_ok=True)
            part = self.battery.with_suffix(".part")
            part.write_bytes(out.getvalue())
            part.replace(self.battery)
