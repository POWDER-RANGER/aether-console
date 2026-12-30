"""The window for one retro game: the picture on the left, the cheat panel beside it, never on top of it.

    python scripts/retro_play.py --game libbet

The console starts this from the Retro arcade shelf and docks the window like any other game. The controller drives
the game directly through SDL. No window grabs the mouse or the keyboard.
"""

from __future__ import annotations

import argparse
import ctypes
import functools
import json
import math
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(ROOT), str(ROOT.parent / "src")) if p not in sys.path]

import retro_ai  # noqa: E402
import retro_shelf  # noqa: E402
from retro_machine import FPS, TWISTS, Machine, game_keys  # noqa: E402
from retro_tag import TagTeam  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.intent_log import IntentLog  # noqa: E402

GAME_W, GAME_H = 160, 144
INK, PANEL, ACCENT, LIGHT, MUTED, FOCUS = "#150809", "#2a1317", "#d9a9ad", "#e9e3d9", "#b3a6a0", "#f2c230"
AUDIO_LIMIT = 48000 * 2 // 8  # bytes queued: an eighth of a second, then new sound is dropped, not delayed


def layout(width: int, height: int) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
    """(picture, panel) rectangles. They never overlap, at any window size."""
    width, height = max(width, 240), max(height, 160)
    side = width * GAME_H > height * GAME_W * 1.25  # wide window: panel beside the picture; tall one: below it
    if side:
        room = max(int(width * 0.30), min(320, width // 2))
        box = (0, 0, width - room, height)
        panel = (width - room, 0, room, height)
    else:
        room = max(int(height * 0.34), min(260, height // 2))
        box = (0, 0, width, height - room)
        panel = (0, height - room, width, room)
    scale = min(box[2] / GAME_W, box[3] / GAME_H)
    w, h = int(GAME_W * scale), int(GAME_H * scale)
    return (box[0] + (box[2] - w) // 2, box[1] + (box[3] - h) // 2, w, h), panel


class Menu:
    """The switches in the panel. Pure state: no drawing, no SDL."""

    def __init__(self, machine: Machine, pilot, tag: TagTeam | None = None):
        self.machine, self.pilot, self.tag = machine, pilot, tag
        self.index = 0
        self.closing = False
        self.message = "Pick a cheat with L1 and R1, switch it with Triangle."

    def rows(self) -> list[tuple[str, str, str, bool]]:
        """(kind, id, label, on)"""
        rows = [("cheat", c.id, c.label, c.on) for c in self.machine.cheats.values()]
        rows += [("twist", name, label, name in self.machine.twists) for name, label in TWISTS.items()]
        if self.pilot and self.pilot.available:
            rows.append(("ai", "ai", "AI player drives", self.pilot.playing and not (self.tag and self.tag.on)))
            if self.tag:
                rows.append(("tag", "tag", "Tag team with the AI", self.tag.on))
        rows.append(("close", "close", "Press again to close" if self.closing else "Close this game", self.closing))
        return rows

    def move(self, by: int) -> None:
        self.index = (self.index + by) % len(self.rows())
        self.closing = False

    def toggle(self, index: int | None = None) -> bool:
        """Switch the chosen row. Returns True when the player asked twice to close the game."""
        rows = self.rows()
        if index is not None:
            if not 0 <= index < len(rows):
                return False
            self.index = index
        kind, ident, label, on = rows[self.index]
        if kind == "close":
            if self.closing:
                return True
            self.closing = True
            return False
        self.closing = False
        if kind == "cheat":
            self.machine.set_cheat(ident, not on)
        elif kind == "twist":
            self.machine.set_twist(ident, not on)
        elif kind == "tag":
            if on:
                self.tag.stop("Player takeover")
            else:
                self.tag.start()
            self.message = self.tag.news()
            return False
        elif on:
            self.pilot.stop("Player takeover")
            self.message = "You have control."
            return False
        else:
            if self.tag:
                self.tag.stop("Player takeover")
            self.pilot.start()
            self.message = "The AI player has control. Any button takes it back."
            return False
        self.message = f"{label}: {'off' if on else 'on'}."
        return False


KEYS = (
    "L1 R1 choose, Triangle switches",
    "L2 rewind, R2 fast forward",
    "L3 save, R3 load",
)


def draw_panel(
    size, title: str, menu: Menu, attempt: str, results, banner=None
) -> tuple[object, list[tuple[int, int, int, int]]]:
    """(Pillow image, the rectangle of each row inside it)."""
    from PIL import Image, ImageDraw, ImageFont

    width, height = size
    image = Image.new("RGB", (max(width, 1), max(height, 1)), INK)
    draw = ImageDraw.Draw(image)
    rows = menu.rows()
    columns = 2 if width > height * 1.4 else 1
    per_column = -(-len(rows) // columns)
    lines = per_column + (11 if banner else 9.5)
    unit = max(9, min(int(height / lines), int(width / columns / 12), 40))
    font, small = ImageFont.load_default(int(unit * 0.62)), ImageFont.load_default(int(unit * 0.5))
    pad = unit // 2

    def fit(text, face, room):
        while text and draw.textlength(text, font=face) > room:
            text = text[:-2].rstrip() + "…" if not text.endswith("…") else text[:-2] + "…"
            if len(text) < 3:
                break
        return text

    def wrap(text, face, room):
        out, line = [], ""
        for word in text.split():
            trial = f"{line} {word}".strip()
            if line and draw.textlength(trial, font=face) > room:
                out.append(line)
                line = word
            else:
                line = trial
        return [*out, line]

    y = pad
    draw.text((pad, y), fit(title, font, width - 2 * pad), fill=ACCENT, font=font)
    y += unit
    draw.text((pad, y), fit(attempt, small, width - 2 * pad), fill=MUTED, font=small)
    y += unit
    if banner:  # whose turn it is, readable from the couch
        mine = not banner.startswith(("AI", "Let go"))
        draw.rectangle((pad, y, width - pad, y + int(unit * 1.3)), fill=FOCUS if mine else ACCENT)
        big = ImageFont.load_default(int(unit * 0.85))
        draw.text((pad + unit // 3, y + unit * 0.12), fit(banner, big, width - 3 * pad), fill=INK, font=big)
        y += int(unit * 1.5)
    boxes, column_width = [], (width - pad) // columns
    for i, (_kind, _ident, label, on) in enumerate(rows):
        column, row = divmod(i, per_column)
        x0, y0 = pad + column * column_width, y + row * unit
        box = (x0, y0, column_width - pad, unit - 2)
        boxes.append(box)
        chosen = i == menu.index
        draw.rectangle(
            (x0, y0, x0 + box[2], y0 + box[3]), fill=PANEL, outline=FOCUS if chosen else PANEL, width=2 if chosen else 1
        )
        mark = unit * 0.2
        cx, cy = x0 + unit * 0.45, y0 + box[3] / 2
        draw.ellipse((cx - mark, cy - mark, cx + mark, cy + mark), fill=FOCUS if on else None, outline=MUTED)
        color = LIGHT if on or chosen else MUTED
        text_y = y0 + (box[3] - unit * 0.62) / 2 - unit * 0.05
        draw.text((x0 + unit, text_y), fit(label, font, box[2] - unit * 1.2), fill=color, font=font)
    y += per_column * unit + pad // 2
    keys_top = height - pad - int(unit * 0.62) * len(KEYS)
    for i, text in enumerate(KEYS):
        draw.text((pad, keys_top + i * int(unit * 0.62)), fit(text, small, width - 2 * pad), fill=MUTED, font=small)
    notes = [menu.message] + [r.line(menu.machine.game.get("goal", {}).get("name", "level")) for r in results[-2:]]
    for note in notes:
        for text in wrap(note, small, width - 2 * pad):
            if y + unit * 0.6 > keys_top:
                break
            draw.text((pad, y), text, fill=LIGHT if note is notes[0] else ACCENT, font=small)
            y += int(unit * 0.62)
        y += unit // 6
    return image, boxes


def attempt_line(machine: Machine) -> str:
    if not machine.game.get("goal"):
        return "Your own cartridge"
    if not machine.helped:
        return "This try: clean"
    return f"This try: with help ({len(machine.helped)})"


PAD_BUTTONS = {  # SDL button number -> the console's button name; the touchpad and PS belong to the console
    0: "SOUTH",
    1: "EAST",
    2: "WEST",
    3: "NORTH",
    4: "BACK",
    6: "START",
    7: "LEFT_THUMB",
    8: "RIGHT_THUMB",
    9: "LEFT_SHOULDER",
    10: "RIGHT_SHOULDER",
    11: "DPAD_UP",
    12: "DPAD_DOWN",
    13: "DPAD_LEFT",
    14: "DPAD_RIGHT",
}
PLAY_BUTTONS = {"SOUTH", "EAST", "WEST", "START", "BACK", "DPAD_UP", "DPAD_DOWN", "DPAD_LEFT", "DPAD_RIGHT"}


def merge(frames) -> GamepadFrame:
    """One pad from several (two controllers, or a controller and the keyboard). The stick pushed furthest wins."""
    buttons, sticks = set(), {"lx": 0.0, "ly": 0.0, "lt": 0.0, "rt": 0.0}
    for f in frames:
        buttons |= f.buttons
        for axis, value in sticks.items():
            if abs(getattr(f, axis)) > abs(value):
                sticks[axis] = getattr(f, axis)
    return GamepadFrame(buttons=frozenset(buttons), **sticks)


class Desk:
    """What the player's controls do, apart from playing: switches, rewind, fast forward, save, load, take over."""

    def __init__(self, machine: Machine, menu: Menu, pilot, slot: Path):
        self.tag = menu.tag
        self.machine, self.menu, self.pilot, self.slot = machine, menu, pilot, slot
        self.before: frozenset[str] = frozenset()
        self.done = False

    def frame(self, pad: GamepadFrame) -> None:
        """One display frame from whatever the player holds now."""
        new = pad.buttons - self.before
        self.before = pad.buttons
        if "LEFT_SHOULDER" in new:
            self.menu.move(-1)
        if "RIGHT_SHOULDER" in new:
            self.menu.move(1)
        if "NORTH" in new and self.menu.toggle():
            self.done = True
        if "LEFT_THUMB" in new:
            self.save()
        if "RIGHT_THUMB" in new:
            self.load()
        rewind, fast = pad.lt > 0.5, pad.rt > 0.5
        play = GamepadFrame(lx=pad.lx, ly=pad.ly, buttons=pad.buttons & PLAY_BUTTONS)
        busy = bool(game_keys(play)) or rewind
        tagging = bool(self.tag and self.tag.on)
        if tagging:
            self.tag.step(busy)
            self.menu.message = self.tag.news() or self.menu.message
        if self.pilot and self.pilot.playing:
            if busy:
                self.pilot.stop("You took control: your input.")
                self.menu.message = "You took control back."
            else:
                self.machine.advance(self.pilot.tick(), "ai")
                if tagging:
                    self.tag.count("ai")
                elif not self.pilot.playing:
                    self.menu.message = f"{self.pilot.why or 'The AI player stopped.'} You have control."
                return
        self.machine.advance(play, "player", rewind=rewind, fast=fast)
        if tagging:
            self.tag.count("player")

    def ask(self, wanted: str) -> None:
        """A gesture the console passed on: "ai" switches the AI player, "stop" stops it. Both end a tag team."""
        tagging = bool(self.tag and self.tag.on)
        if tagging or self.pilot.playing or wanted == "stop":
            reason = "STOP" if wanted == "stop" else "Player took control back"
            if tagging:
                self.tag.stop(reason)
            self.pilot.stop(reason)
            self.menu.message = "You have control."
        else:
            self.pilot.start()
            self.menu.message = "The AI player has control. Any button takes it back."

    def hide(self) -> None:
        """The library or another screen is in front: the game waits, and nobody plays it."""
        if self.tag and self.tag.on:
            self.tag.stop("The game was hidden", "Tag team stopped while the game was hidden.", by_player=False)
            self.menu.message = self.tag.news()
        self.pilot.stop("The game was hidden", by_player=False)

    def save(self) -> None:
        self.slot.parent.mkdir(parents=True, exist_ok=True)
        part = self.slot.with_suffix(".part")
        part.write_bytes(self.machine.save_state())
        part.replace(self.slot)
        self.menu.message = "Saved. R3 or F9 goes back to it."

    def load(self) -> None:
        try:
            self.machine.load_state(self.slot.read_bytes())
            self.menu.message = "Loaded your save."
        except FileNotFoundError:
            self.menu.message = "Nothing saved yet. L3 or F5 saves."
        except (OSError, ValueError, KeyError) as err:
            self.menu.message = f"That save could not be loaded: {err}"


class OneCopy:
    """Two copies of the same game would fight over its save. The lock goes away with the process."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.mine = True
        except OSError:
            self.mine = False


def write_result(path: Path, game: str, result, **more) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "game": game, **result.__dict__, **more}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


CUES = {"count": (660, 0.07, 0.25, 0), "player": (990, 0.22, 0.9, 260), "ai": (440, 0.22, 0.4, 160)}


@functools.lru_cache
def tone(rate: int, pitch: int, seconds: float) -> bytes:
    """A soft beep in the emulator's own sound format: signed 8 bit, stereo."""
    count = int(rate * seconds)
    wave = (int(34 * (1 - i / count) * math.sin(2 * math.pi * pitch * i / rate)) for i in range(count))
    return b"".join((v & 0xFF).to_bytes(1, "little") * 2 for v in wave)


def mix(sound: bytes, beep: bytes) -> bytes:
    import numpy as np

    n = min(len(sound), len(beep))
    both = np.frombuffer(sound, np.int8).astype(np.int16)
    both[:n] += np.frombuffer(beep[:n], np.int8)
    return np.clip(both, -128, 127).astype(np.int8).tobytes()


class Window:
    def __init__(self, title: str, size=(1280, 720)):
        import sdl2

        self.sdl = sdl2
        sdl2.SDL_SetHint(b"SDL_WINDOWS_DPI_AWARENESS", b"permonitorv2")
        if sdl2.SDL_Init(sdl2.SDL_INIT_VIDEO | sdl2.SDL_INIT_GAMECONTROLLER):
            raise RuntimeError(sdl2.SDL_GetError().decode())
        flags = sdl2.SDL_WINDOW_RESIZABLE | sdl2.SDL_WINDOW_SHOWN
        middle = sdl2.SDL_WINDOWPOS_CENTERED
        self.window = sdl2.SDL_CreateWindow(title.encode(), middle, middle, *size, flags)
        self.renderer = sdl2.SDL_CreateRenderer(self.window, -1, 0) if self.window else None
        if not self.renderer:
            raise RuntimeError(sdl2.SDL_GetError().decode())
        self.screen = sdl2.SDL_CreateTexture(
            self.renderer, sdl2.SDL_PIXELFORMAT_RGB24, sdl2.SDL_TEXTUREACCESS_STREAMING, GAME_W, GAME_H
        )
        self.panel, self.panel_key, self.boxes = None, None, []
        self.audio = self.rate = 0
        self.beep = b""
        self.pads: dict[int, object] = {}
        self.hidden = self.quit = False
        self.pressed: list[int] = []
        self.clicks: list[tuple[int, int]] = []

    def open_audio(self, rate: int) -> None:
        """A PC with no sound device still plays, silently."""
        sdl = self.sdl
        if sdl.SDL_InitSubSystem(sdl.SDL_INIT_AUDIO):
            return
        self.rate = rate
        want = sdl.SDL_AudioSpec(rate, sdl.AUDIO_S8, 2, 512)
        self.audio = sdl.SDL_OpenAudioDevice(None, 0, ctypes.byref(want), None, 0)
        if self.audio:
            sdl.SDL_PauseAudioDevice(self.audio, 0)

    def cue(self, name: str) -> None:
        """Whose turn it is, for a player who is watching the game and not the panel."""
        pitch, seconds, strength, rumble = CUES[name]
        if self.rate:
            self.beep = tone(self.rate, pitch, seconds)
        for pad in self.pads.values():
            self.sdl.SDL_GameControllerRumble(pad, int(strength * 65535), int(strength * 65535), rumble or 90)

    def play(self, sound: bytes) -> None:
        if self.beep and sound:
            sound, self.beep = mix(sound, self.beep), self.beep[len(sound) :]
        if self.audio and sound and self.sdl.SDL_GetQueuedAudioSize(self.audio) < AUDIO_LIMIT:
            self.sdl.SDL_QueueAudio(self.audio, sound, len(sound))

    def focused(self) -> bool:
        return bool(self.sdl.SDL_GetWindowFlags(self.window) & self.sdl.SDL_WINDOW_INPUT_FOCUS)

    def size(self) -> tuple[int, int]:
        w, h = ctypes.c_int(), ctypes.c_int()
        self.sdl.SDL_GetRendererOutputSize(self.renderer, ctypes.byref(w), ctypes.byref(h))
        return w.value, h.value

    def pump(self) -> None:
        sdl, event = self.sdl, self.sdl.SDL_Event()
        self.pressed, self.clicks = [], []
        while sdl.SDL_PollEvent(ctypes.byref(event)):
            kind = event.type
            if kind == sdl.SDL_QUIT:
                self.quit = True
            elif kind == sdl.SDL_WINDOWEVENT:
                if event.window.event in (sdl.SDL_WINDOWEVENT_HIDDEN, sdl.SDL_WINDOWEVENT_MINIMIZED):
                    self.hidden = True
                elif event.window.event in (sdl.SDL_WINDOWEVENT_SHOWN, sdl.SDL_WINDOWEVENT_RESTORED):
                    self.hidden = False
            elif kind == sdl.SDL_KEYDOWN and not event.key.repeat:
                self.pressed.append(event.key.keysym.sym)
            elif kind == sdl.SDL_MOUSEBUTTONDOWN and event.button.button == 1:
                self.clicks.append((event.button.x, event.button.y))
            elif kind == sdl.SDL_CONTROLLERDEVICEADDED:
                pad = sdl.SDL_GameControllerOpen(event.cdevice.which)
                if pad:
                    self.pads[sdl.SDL_JoystickInstanceID(sdl.SDL_GameControllerGetJoystick(pad))] = pad
            elif kind == sdl.SDL_CONTROLLERDEVICEREMOVED:
                pad = self.pads.pop(event.cdevice.which, None)
                if pad:
                    sdl.SDL_GameControllerClose(pad)

    def controls(self) -> GamepadFrame:
        """Everything the player holds now, from every controller and the keyboard."""
        if not self.focused():
            return GamepadFrame()
        sdl, frames = self.sdl, []
        for pad in self.pads.values():
            axis = lambda n, pad=pad: sdl.SDL_GameControllerGetAxis(pad, n) / 32767  # noqa: E731
            down = {name for n, name in PAD_BUTTONS.items() if sdl.SDL_GameControllerGetButton(pad, n)}
            frames.append(GamepadFrame(axis(0), -axis(1), 0, 0, axis(4), axis(5), frozenset(down)))
        keys = sdl.SDL_GetKeyboardState(None)
        held = {name for code, name in self.keymap().items() if keys[code]}
        frames.append(
            GamepadFrame(lt=float(keys[sdl.SDL_SCANCODE_R]), rt=float(keys[sdl.SDL_SCANCODE_TAB]), buttons=held)
        )
        return merge(frames)

    def keymap(self) -> dict[int, str]:
        sdl = self.sdl
        return {
            sdl.SDL_SCANCODE_UP: "DPAD_UP",
            sdl.SDL_SCANCODE_DOWN: "DPAD_DOWN",
            sdl.SDL_SCANCODE_LEFT: "DPAD_LEFT",
            sdl.SDL_SCANCODE_RIGHT: "DPAD_RIGHT",
            sdl.SDL_SCANCODE_X: "SOUTH",
            sdl.SDL_SCANCODE_Z: "EAST",
            sdl.SDL_SCANCODE_RETURN: "START",
            sdl.SDL_SCANCODE_BACKSPACE: "BACK",
            sdl.SDL_SCANCODE_PAGEUP: "LEFT_SHOULDER",
            sdl.SDL_SCANCODE_PAGEDOWN: "RIGHT_SHOULDER",
            sdl.SDL_SCANCODE_SPACE: "NORTH",
            sdl.SDL_SCANCODE_F5: "LEFT_THUMB",
            sdl.SDL_SCANCODE_F9: "RIGHT_THUMB",
        }

    def draw(self, picture, key, make_panel) -> None:
        """make_panel(size) is called only when what the panel shows has changed."""
        sdl = self.sdl
        screen, panel = layout(*self.size())
        if self.panel_key != (panel, key):
            image, boxes = make_panel(panel[2:])
            self.boxes = [(panel[0] + x, panel[1] + y, w, h) for x, y, w, h in boxes]
            if self.panel:
                sdl.SDL_DestroyTexture(self.panel)
            self.panel = sdl.SDL_CreateTexture(
                self.renderer, sdl.SDL_PIXELFORMAT_RGB24, sdl.SDL_TEXTUREACCESS_STATIC, image.width, image.height
            )
            sdl.SDL_UpdateTexture(self.panel, None, image.tobytes(), image.width * 3)
            self.panel_key = (panel, key)
        sdl.SDL_UpdateTexture(self.screen, None, picture.tobytes(), GAME_W * 3)
        sdl.SDL_SetRenderDrawColor(self.renderer, 21, 8, 9, 255)
        sdl.SDL_RenderClear(self.renderer)
        sdl.SDL_RenderCopy(self.renderer, self.screen, None, sdl.SDL_Rect(*screen))
        sdl.SDL_RenderCopy(self.renderer, self.panel, None, sdl.SDL_Rect(*panel))
        sdl.SDL_RenderPresent(self.renderer)

    def row_at(self, x: int, y: int) -> int | None:
        for i, (bx, by, bw, bh) in enumerate(self.boxes):
            if bx <= x < bx + bw and by <= y < by + bh:
                return i
        return None

    def close(self) -> None:
        for pad in self.pads.values():
            self.sdl.SDL_GameControllerClose(pad)
        if self.audio:
            self.sdl.SDL_CloseAudioDevice(self.audio)
        self.sdl.SDL_DestroyWindow(self.window)
        self.sdl.SDL_Quit()


def play(game: dict, rom: bytes, root: Path, seconds: float | None = None) -> int:
    saves = root / "saves"
    lock = OneCopy(saves / f"{game['id']}.lock")
    if not lock.mine:
        return 3
    try:
        codes = (root / "my codes" / f"{game['id']}.txt").read_text(encoding="utf-8-sig")
    except OSError:
        codes = ""
    machine = Machine(rom, game, codes, saves / f"{game['id']}.sav")
    log = IntentLog(root / "runs" / f"{time.time_ns()}.jsonl")
    window = Window(retro_shelf.window_title(game["title"]))
    pilot = retro_ai.RetroPilot(machine, log, window.focused)
    tag = TagTeam(machine, pilot)
    menu = Menu(machine, pilot, tag)
    if machine.bad_codes:
        menu.message = "Your codes: " + "; ".join(machine.bad_codes)
    desk = Desk(machine, menu, pilot, saves / f"{game['id']}.state")
    window.open_audio(machine.boy.sound.sample_rate)
    told = 0
    retro_shelf.take_request(root)
    started = due = time.perf_counter()
    try:
        while not (window.quit or desk.done or seconds is not None and time.perf_counter() - started > seconds):
            window.pump()
            for x, y in window.clicks:
                row = window.row_at(x, y)
                if row is not None and menu.toggle(row):
                    desk.done = True
            told += 1
            wanted = retro_shelf.take_request(root) if told % 6 == 0 else None
            if wanted and pilot.available:
                desk.ask(wanted)
            if window.hidden:
                desk.hide()
                time.sleep(0.05)
                due = time.perf_counter()
                continue
            count = len(machine.results)
            desk.frame(window.controls())
            for result in machine.results[count:]:
                more = {"mode": "tag team", tag.points_name: dict(tag.points)} if tag.on else {}
                write_result(root / "results.jsonl", game["id"], result, **more)
            for cue in tag.cues:
                window.cue(cue)
            tag.cues.clear()
            window.play(machine.sound)
            line, banner = attempt_line(machine), tag.banner()
            if banner and tag.points_at:
                line = f"{tag.tally()}. {line}"
            key = (tuple(menu.rows()), menu.index, menu.message, line, len(machine.results), banner)
            window.draw(
                machine.picture(),
                key,
                lambda size, line=line, banner=banner: draw_panel(
                    size, game["title"], menu, line, machine.results, banner
                ),
            )
            due += 1 / FPS
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(wait)
            elif wait < -0.25:  # fell far behind (the PC slept): do not race to catch up
                due = time.perf_counter()
    finally:
        pilot.close()
        machine.close()
        window.close()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--game", help="a game from the Retro arcade shelf")
    which.add_argument("--own", help="the id of a file in the my cartridges folder")
    parser.add_argument("--seconds", type=float, help="close by itself after this long (for checks)")
    args = parser.parse_args(argv)
    root = retro_shelf.home()
    if args.game:
        game = retro_shelf.load().get(args.game)
        if not game or not retro_shelf.installed(game, root):
            print(f"{args.game}: not on the shelf, or its file is missing. Use Get it free in the Game Library.")
            return 2
        rom = retro_shelf.rom_path(game, root).read_bytes()
    else:
        path = next((p for p in retro_shelf.own_cartridges(root) if retro_shelf.own_id(p) == args.own), None)
        if not path:
            print(f"{args.own}: no such file in the my cartridges folder")
            return 2
        game, rom = {"id": args.own, "title": path.stem}, path.read_bytes()
    return play(game, rom, root, args.seconds)


if __name__ == "__main__":
    raise SystemExit(main())
