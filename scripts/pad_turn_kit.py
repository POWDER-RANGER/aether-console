"""Put the controller switch beside a game, take it out again, or check it live. Prints to the terminal only.

  python scripts/pad_turn_kit.py status  <game folder>
  python scripts/pad_turn_kit.py check   <game folder>    the whole live test: puts it in, tries it, takes it out
  python scripts/pad_turn_kit.py install <game folder>    to keep it
  python scripts/pad_turn_kit.py undo    <game folder>

Start with the game closed. Nothing here starts or closes it. The check presses buttons only on the title menu, through a
Governor, while the game is in front.
What the switch does: game-packs/mgs1/pad-turn/README.md
"""

import argparse
import hashlib
import shutil
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "game-packs/mgs1/pad-turn"
GAME = "mgsi.exe"
TOUCHED = ("dinput.dll", "dinput_next.dll", "dixi.ini")  # what is copied for safety; dixi.ini is never changed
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
    for path in (folder / name for name in TOUCHED):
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
    return backup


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


# ---- the live check -------------------------------------------------------------------------------------------------

HOLD_S, SETTLE_S = 0.15, 0.8
MOVED = 0.3  # of 255: a few rows of text on an otherwise still menu
CONFIRMS = ("WEST", "EAST", "SOUTH", "NORTH", "START")
DUALSENSES = (0x0CE6, 0x0DF2)
TITLE = "Metal Gear Solid PC"


def read_files(folder, say=print):
    """What the game's own files say about the AI's buttons and the DualSense's. Returns the buttons a profile needs."""
    import ai_pad

    ini, config = folder / "dixi.ini", folder / "mgs.cfg"
    actions = ai_pad.game_buttons(config.read_bytes()) if config.is_file() else None
    if not actions:
        say(f"        buttons not read: {config.name} is missing or not laid out as expected")
        return {}
    wanted = ai_pad.ai_buttons(actions)
    say(f"        the AI has to press: {', '.join(f'{move} = {name}' for move, name in wanted.items())}")
    sections = ai_pad.wrapper_sections(ini.read_text(encoding="utf-8", errors="replace")) if ini.is_file() else {}
    if section := sections.get(ai_pad.DUALSENSE_ID):
        yours = {move: ai_pad.players_button(section, actions[ai_pad.WANTED[move]]) for move in ("confirm", "cancel")}
        say(f"        on your DualSense: {', '.join(f'{move} = {name}' for move, name in yours.items())}")
    else:
        say(f"        the DualSense is not in the wrapper's list ({len(sections)} controllers)")
    return wanted


def changed(a, b):
    """How much the picture differs, 0 to 255."""
    from PIL import ImageChops, ImageStat

    small = [picture.convert("L").resize((160, 90)) for picture in (a, b)]
    return ImageStat.Stat(ImageChops.difference(*small)).mean[0]


def try_button(button, press, win, wait):
    """(did the game read it, how much the picture changed, what it changes by itself). None: the game was not in front."""
    if not win.front():
        return None
    first = win.picture()
    wait(HOLD_S + SETTLE_S)
    second = win.picture()
    if not win.front():
        return None
    heard = press(button)
    wait(SETTLE_S)
    if not win.front():
        return None
    return heard, changed(second, win.picture()), changed(first, second)


def try_menu(press, win, wait, wanted, say=print):
    """D-pad first, then what could confirm, up to the first that does something, then cancel to come back."""
    result = {"heard": False, "moved": False, "confirm": None, "cancel": None}

    def one(button):
        got = try_button(button, press, win, wait)
        if got is None:
            say(f"        {button:<10} not pressed or not judged: the game was not in front")
            return False
        heard, by, idle = got
        moved = by > max(MOVED, 3 * idle)
        result["heard"] |= heard
        say(f"        {button:<10} game read it: {'YES' if heard else 'NO':<4} menu moved: {'YES' if moved else 'NO':<4} "
            f"(picture {by:.1f}, by itself {idle:.1f})")  # fmt: skip
        return moved

    result["moved"] = [one("DPAD_DOWN"), one("DPAD_UP")] != [False, False]
    for button in candidates(wanted):
        if one(button):
            result["confirm"] = button
            break
    if result["confirm"] and (cancel := wanted.get("cancel")):
        result["cancel"] = cancel if one(cancel) else None
    return result


def candidates(wanted):
    """The button the game's own files point to goes first."""
    first = wanted.get("confirm")
    return tuple(dict.fromkeys(([first] if first else []) + list(CONFIRMS)))


def make_press(gov, out, clock=time.monotonic, sleep=time.sleep):
    """press(button) and wait(seconds), both ticking the Governor, because a turn that is not refreshed ends."""
    from aether.control.intent import GamepadFrame, IntentPacket, Source

    seq = [0]

    def wait(seconds):
        heard, end = False, clock() + seconds
        while clock() < end:
            gov.tick()
            heard |= bool(out.frame.buttons) and out.heard
            sleep(1 / 240)
        return heard

    def press(button):
        seq[0] += 1
        frames = (GamepadFrame(buttons=frozenset({button})),) * round(HOLD_S * 120) + (GamepadFrame.neutral(),)
        packet = IntentPacket(seq=seq[0], source=Source.PLAYER, created_at=clock(), ttl_ms=500, frames=frames,
                              frame_dt_ms=1000 / 120, note=f"menu check {button}")  # fmt: skip
        gov.handle("intent", packet.to_dict())
        return wait(HOLD_S + 0.4)  # the motor waits a moment before a press, as a hand does

    return press, wait


def player_press(win, seconds, sleep=time.sleep, clock=time.monotonic):
    """Waits for a press on the player's own DualSense. None: no press seen. Otherwise whether the menu moved with it."""
    rest, last, end = win.joys(), win.picture(), clock() + seconds
    before = last
    while clock() < end:
        sleep(0.1)
        joys = win.joys()
        if win.front() and any(joys.get(slot, state) != state for slot, state in rest.items()):
            sleep(SETTLE_S)
            return changed(before, win.picture()) > max(MOVED, 3 * changed(before, last))
        rest, before, last = joys, last, win.picture()
    return None


def windows_side():
    """The game's window, its picture and the DualSense."""
    import ctypes as ct
    from ctypes import wintypes as wt

    from native_view import process_of
    from PIL import ImageGrab

    user, winmm = ct.WinDLL("user32"), ct.WinDLL("winmm")
    user.SetProcessDPIAware()  # or a scaled screen gives the window's place in other units than its picture
    user.FindWindowW.restype = user.GetForegroundWindow.restype = wt.HWND
    user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))

    class Joy(ct.Structure):
        _fields_ = [(k, wt.DWORD) for k in "size flags x y z r u v buttons held pov r1 r2".split()]

    class Caps(ct.Structure):
        _fields_ = [("vendor", wt.WORD), ("product", wt.WORD), ("rest", ct.c_byte * 724)]

    def joys():
        found = {}
        for slot in range(16):
            state, caps = Joy(), Caps()
            state.size, state.flags = ct.sizeof(state), 255
            if winmm.joyGetPosEx(slot, ct.byref(state)) == 0:
                winmm.joyGetDevCapsW(slot, ct.byref(caps), ct.sizeof(caps))
                if caps.vendor == 0x054C and caps.product in DUALSENSES:
                    found[slot] = (state.buttons, state.pov)
        return found

    def window():
        return user.FindWindowW(None, TITLE)

    def picture():
        rect = wt.RECT()
        user.GetWindowRect(window(), ct.byref(rect))
        return ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom), all_screens=True)

    def front():
        hwnd = window()
        return bool(hwnd) and user.GetForegroundWindow() == hwnd

    return SimpleNamespace(joys=joys, window=window, picture=picture, front=front, pid=lambda: process_of(window()))


def loaded_files(pid, say=print):
    import psutil

    try:
        loaded = {Path(m.path).name.lower(): m.path for m in psutil.Process(pid).memory_maps() if m.path}
    except (psutil.Error, OSError) as err:  # a game run as administrator does not show them; the check goes on
        say(f"        the files the game has loaded: not readable ({type(err).__name__})")
        return
    for name in ("dinput.dll", "dinput_next.dll", "dinput8.dll", "winmm.dll", "xinput1_3.dll", "xinput1_4.dll",
                 "xinput9_1_0.dll"):  # fmt: skip
        say(f"        {name:<16} {loaded.get(name, 'no')}")


def wait_for(condition, seconds, sleep=time.sleep, clock=time.monotonic):
    end = clock() + seconds
    while clock() < end:
        if condition():
            return True
        sleep(0.2)
    return False


def ais_turn(win, wanted, turn, say=print):
    from controller_overlay import ObservedOutput

    from aether.control.adapters import DryRunAdapter
    from aether.control.governor import Governor
    from aether.control.motor import MotorModel
    from aether.control.policy import GovernorConfig
    from aether.control.safety import KillSwitch

    out, no_log = (
        ObservedOutput(DryRunAdapter(keep=1)),
        SimpleNamespace(append=lambda *a, **k: None, close=lambda **k: None),
    )
    gov = Governor(GovernorConfig(), MotorModel(), out, no_log, KillSwitch(), win.front)
    out.lend(turn, win.pid())
    try:
        press, wait = make_press(gov, out)
        wait(0.3)
        return try_menu(press, win, wait, wanted, say)
    finally:
        out.give_back()
        gov.close()


def verdict(before, ai, after):
    own = {None: "NOT TESTED, no press seen", True: "YES", False: "NO"}
    ai = ai or {"heard": None, "moved": False, "confirm": None, "cancel": None}
    return (
        f"the DualSense moves the menu before the AI's turn: {own[before]}",
        f"the game reads the AI: {own[ai['heard']]}",
        f"the AI moves the menu: {'YES' if ai['moved'] or ai['confirm'] else 'NO'}",
        f"confirm: {ai['confirm'] or 'none found'}   cancel: {ai['cancel'] or 'none found'}",
        f"the DualSense moves the menu after the AI's turn: {own[after]}",
    )


def check(folder, win=None, is_running=running, turn=None, say=print):
    """Puts the switch in, tries it and takes it out again, so the game's folder ends as it began."""
    closed_game(folder, is_running)
    if win is None and sys.platform != "win32":
        raise Refused("the live check needs Windows")
    say("== 1 of 5: the game's own files")
    wanted, before = read_files(folder, say), hashes(folder)
    say("== 2 of 5: the switch goes in")
    kept, backup = ours(folder / "dinput.dll"), None
    new_parent = not (folder.parent / "backups").exists()
    if kept:
        say("        it is in already, and stays in afterwards")
    else:
        backup = install(folder, is_running)
    first = ai = last = None
    try:
        from aether.control.pad_turn import PadTurn

        win, turn = win or windows_side(), turn or PadTurn()
        say("== 3 of 5: start the game now, with the DualSense on. Waiting up to 5 minutes for its window.")
        if wait_for(win.window, 300):
            say("At the title menu, press DOWN once on the DualSense's D-pad. Waiting up to 5 minutes.")
            first = player_press(win, 300)
            loaded_files(win.pid(), say)
            if first is not None:
                say("== 4 of 5: the AI's turn. Leave everything alone for about 20 seconds.")
                ai = ais_turn(win, wanted, turn, say)
                say("== 5 of 5: your turn. Press DOWN once on the DualSense's D-pad again.")
                last = player_press(win, 60)
        say("\n== RESULT")
        for line in verdict(first, ai, last):
            say(f"  {line}")
    finally:
        if not kept:
            take_out(folder, before, backup, new_parent, is_running, say)


def hashes(folder):
    return {name: sha(folder / name) for name in TOUCHED if (folder / name).is_file()}


def take_out(folder, before, backup, new_parent, is_running, say=print):
    say("\nClose the game now. The switch comes out by itself then. Waiting up to 10 minutes.")
    if not wait_for(lambda: not is_running(), 600):
        say(f'The game is still open. Once it is closed: python scripts/pad_turn_kit.py undo "{folder}"')
        return
    undo(folder, is_running)
    if hashes(folder) == before:
        shutil.rmtree(backup)
        if new_parent:
            backup.parent.rmdir()
        say("The game's folder is as it was, and the copies made for safety are gone.")
    else:
        say(f"The game's files differ from before. The copies are in {backup}")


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
    except KeyboardInterrupt:
        print("Stopped.")
        status(a.folder)
        return 1
    except OSError as err:
        print(f"FAILED: {err}")
        status(a.folder)
        return 2
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    sys.exit(main())
