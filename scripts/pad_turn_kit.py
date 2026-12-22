"""Put the controller switch beside a game, take it out again, or check it live. Prints to the terminal only.

  python scripts/pad_turn_kit.py status  <game folder>
  python scripts/pad_turn_kit.py install <game folder>
  python scripts/pad_turn_kit.py undo    <game folder>
  python scripts/pad_turn_kit.py check   <game folder>    with the game open at its title menu

Close the game before install or undo: neither goes on while it is open, and neither closes it.
What the switch does: game-packs/mgs1/pad-turn/README.md
"""

import argparse
import hashlib
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "game-packs/mgs1/pad-turn"
GAME = "mgsi.exe"
MARK = b"Local\\AetherPadTurn"  # in every version of our DLL and in no other


class Refused(Exception):
    """Nothing was changed; the text says why."""


def step(n, of, text):
    print(f"[{'#' * n}{'.' * (of - n)}] {n}/{of}  {text}", flush=True)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def ours(path):
    return path.is_file() and MARK in path.read_bytes()


def running():
    import psutil

    return [p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == GAME]


def closed_game(folder, is_running):
    if not (folder / GAME).is_file():
        raise Refused(f"{GAME} is not in {folder}")
    if pids := is_running():
        raise Refused(f"{GAME} is open (process {', '.join(map(str, pids))}). Close it yourself, then run this again.")


def status(folder):
    dll, kept = folder / "dinput.dll", folder / "dinput_next.dll"
    state = "INSTALLED" if ours(dll) else "NOT INSTALLED"
    print(f"{state} in {folder}")
    for path in (dll, kept, folder / "dixi.ini"):
        print(
            f"  {path.name:<16} {sha(path)[:16] + '  ' + str(path.stat().st_size) + ' bytes' if path.is_file() else 'none'}"
        )
    return state


def install(folder, is_running=running, source=KIT):
    new, dll, kept = source / "dinput.dll", folder / "dinput.dll", folder / "dinput_next.dll"
    closed_game(folder, is_running)
    step(1, 5, f"{GAME} found and closed")
    if sha(new) != (source / "SHA256SUMS").read_text().split()[0]:
        raise Refused(f"{new} does not match SHA256SUMS")
    step(2, 5, f"the new dinput.dll is the one in the repository ({sha(new)[:16]})")
    if kept.exists() and dll.exists() and not ours(dll):
        raise Refused("both dinput.dll and dinput_next.dll are there already and neither is ours. Look at them first.")
    backup = folder.parent / "backups" / time.strftime("pad-turn-%Y%m%d-%H%M%S")
    backup.mkdir(parents=True)
    for path in (dll, kept, folder / "dixi.ini"):
        if path.is_file():
            shutil.copy2(path, backup)
    step(3, 5, f"copies of the files it touches are in {backup}")
    moved = dll.is_file() and not ours(dll)
    if moved:
        dll.rename(kept)
    try:
        shutil.copyfile(new, dll)
        if sha(dll) != sha(new):
            raise OSError("the copy differs from the original")
    except OSError:
        dll.unlink(missing_ok=True)
        if moved:
            kept.rename(dll)
        raise
    step(4, 5, "the game's own dinput.dll is dinput_next.dll" if kept.is_file() else "the game had no other dinput.dll")
    step(5, 5, f'installed. To take it out: python scripts/pad_turn_kit.py undo "{folder}"')


def undo(folder, is_running=running):
    dll, kept = folder / "dinput.dll", folder / "dinput_next.dll"
    closed_game(folder, is_running)
    step(1, 3, f"{GAME} found and closed")
    if not ours(dll):
        raise Refused("the switch is not installed here")
    dll.unlink()
    step(2, 3, "the switch is gone")
    if kept.is_file():
        kept.rename(dll)
    step(3, 3, "the game's own dinput.dll is back" if dll.is_file() else "the game uses the Windows one again")


# ---- live check: Windows, with the game open ------------------------------------------------------------------------

BUTTONS = ("DPAD_DOWN", "DPAD_UP", "WEST", "NORTH", "EAST", "SOUTH", "START")


def changed(a, b):
    """Share of the picture that differs."""
    from PIL import ImageChops

    small = [picture.convert("L").resize((160, 120)) for picture in (a, b)]
    return sum(ImageChops.difference(*small).histogram()[24:]) / (160 * 120)


def check(folder):
    sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]  # this copy, whatever else is installed
    import ctypes
    from ctypes import wintypes as wt

    import psutil
    from controller_overlay import ObservedOutput
    from native_view import process_of, take_foreground
    from PIL import ImageGrab

    from aether.control.adapters import DryRunAdapter
    from aether.control.governor import Governor
    from aether.control.intent import GamepadFrame, IntentPacket, Source
    from aether.control.intent_log import IntentLog
    from aether.control.motor import MotorModel
    from aether.control.pad_turn import READER, PadTurn
    from aether.control.policy import GovernorConfig
    from aether.control.safety import KillSwitch

    user = ctypes.windll.user32
    user.FindWindowW.restype = user.GetForegroundWindow.restype = wt.HWND
    window = user.FindWindowW(None, "Metal Gear Solid PC")
    if not window:
        raise Refused("Metal Gear Solid is not open. Open it at its title menu first.")
    pid = process_of(window)
    loaded = {Path(m.path).name.lower(): m.path for m in psutil.Process(pid).memory_maps() if m.path}
    step(1, 5, "what the game loaded for controllers:")
    for name in (
        "dinput.dll",
        "dinput_next.dll",
        "dinput8.dll",
        "winmm.dll",
        "xinput1_3.dll",
        "xinput1_4.dll",
        "xinput9_1_0.dll",
    ):
        print(f"        {name:<16} {loaded.get(name, 'no')}")

    turn = PadTurn()
    in_front = lambda: process_of(user.GetForegroundWindow()) == pid  # noqa: E731
    out = ObservedOutput(DryRunAdapter(keep=1))
    import tempfile

    with tempfile.TemporaryDirectory() as scratch:  # the Governor needs a log; nothing of it is kept
        log = IntentLog(Path(scratch) / "check.jsonl")
        gov = Governor(GovernorConfig(), MotorModel(), out, log, KillSwitch(), in_front)
        seq = 0

        def run(seconds, frame=None):
            nonlocal seq
            if frame:
                seq += 1
                packet = IntentPacket(seq=seq, source=Source.PLAYER, created_at=time.monotonic(), ttl_ms=300,
                                      frames=(frame,) * 9 + (GamepadFrame.neutral(),), frame_dt_ms=1000 / 60)  # fmt: skip
                gov.handle("intent", packet.to_dict())
            heard, end = False, time.monotonic() + seconds
            while time.monotonic() < end:
                gov.tick()
                heard |= out.heard
                time.sleep(0.008)
            return heard

        def picture():
            rect = wt.RECT()
            user.GetWindowRect(window, ctypes.byref(rect))
            return ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom), all_screens=True)

        try:
            take_foreground(window)
            time.sleep(0.5)
            if not in_front():
                raise Refused("the game would not come to the front. Click on it once, then run this again.")
            before = READER.unpack(turn.view[36:52])[3]
            first = picture()
            time.sleep(1.5)
            idle = changed(first, picture())
            reads = (READER.unpack(turn.view[36:52])[3] - before) / 1.5
            step(2, 5, f"the game reads its controller {reads:.0f} times a second; the still menu changes {idle:.1%}")
            step(3, 5, "the AI's turn: one button at a time")
            for button in BUTTONS:
                if not in_front():
                    raise Refused("another window came to the front, so the check stopped")
                out.lend(turn, pid)
                run(0.3)
                shot = picture()
                heard = run(1.2, GamepadFrame(buttons=frozenset({button})))
                moved = changed(shot, picture())
                print(
                    f"        {button:<10} game heard the AI: {'YES' if heard else 'NO':<4} picture changed {moved:.1%}"
                )
        finally:
            gov.close()
            out.unplug()
        step(4, 5, "your turn: press buttons on the DualSense for 10 seconds")
        most, last, end = 0.0, picture(), time.monotonic() + 10
        while time.monotonic() < end:
            time.sleep(0.25)
            now = picture()
            most, last = max(most, changed(last, now)), now
        print(f"        largest change in the picture: {most:.1%} (still menu {idle:.1%})")
        log.close()
    step(5, 5, "done. Nothing was written, and the player has the controls.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("status", "install", "undo", "check"))
    ap.add_argument("folder", type=Path)
    a = ap.parse_args(argv)
    try:
        {"status": status, "install": install, "undo": undo, "check": check}[a.what](a.folder)
    except Refused as err:
        print(f"STOPPED, nothing changed: {err}")
        return 1
    except OSError as err:
        print(f"FAILED: {err}")
        status(a.folder)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
