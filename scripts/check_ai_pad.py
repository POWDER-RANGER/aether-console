"""Live check: which virtual pad and which button a game takes, with the player's own controller still connected.

    python scripts/check_ai_pad.py --folder <the game's folder>                       only reads and prints
    python scripts/check_ai_pad.py --folder <the game's folder> --pad ds4             tries that pad on the title menu

Prints to the terminal and writes no files. It starts nothing: with --pad it plugs the pad in and waits for you to
start the game. Every press goes through a Governor, only while the game is in front, and only on the title menu, which
holds no save list until "load" is chosen. Ctrl+C ends it and takes the pad out.
"""

import argparse
import sys
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import ai_pad  # noqa: E402

HOLD_S, SETTLE_S = 0.15, 0.8
CONFIRMS = ("WEST", "EAST", "SOUTH", "NORTH", "START")
SONY = {0x0CE6: "DualSense", 0x0DF2: "DualSense Edge", 0x05C4: "DS4 (the AI's, if --pad ds4)", 0x09CC: "DS4"}


def read_files(folder, say=print):
    """What the game's own files say about both pads. Returns kind -> the buttons a profile would need."""
    ini, config, wanted = Path(folder) / "dixi.ini", Path(folder) / "mgs.cfg", {}
    sections = ai_pad.wrapper_sections(ini.read_text(encoding="utf-8", errors="replace")) if ini.is_file() else {}
    actions = ai_pad.game_buttons(config.read_bytes()) if config.is_file() else None
    say(f"input wrapper list: {len(sections)} controllers" if sections else f"no controller list at {ini}")
    for kind, ident in ai_pad.IDS.items():
        section = sections.get(ident)
        say(f"  {kind} ({ident}): " + (f"listed, line {section['line']}" if section else "NOT LISTED"))
        if section and actions:
            arrives = ai_pad.pad_buttons(kind, section)
            say("    " + ", ".join(f"{name} = {arrives.get(actions[name], '-')}" for name in ai_pad.ACTIONS[:9]))
            say(f"    pause menu = {arrives.get(actions['pause menu'], '-')}")
            wanted[kind] = ai_pad.buttons_for_moves(actions, arrives)
            say(f"    profile buttons: {wanted[kind]}")
    if not actions:
        say(f"  button config not read: {config} is missing or not laid out as expected")
    return wanted


def changed(before, after):
    from PIL import ImageChops, ImageStat

    small = [picture.convert("L").resize((160, 90)) for picture in (before, after)]
    return ImageStat.Stat(ImageChops.difference(*small)).mean[0]


def try_button(button, press, picture, front, sleep=time.sleep):
    """Whether one press moves the picture more than the menu moves by itself. None when the game is not in front."""
    if not front():
        return None
    first = picture()
    sleep(HOLD_S + SETTLE_S)
    second = picture()
    quiet = changed(first, second)
    if not front():
        return None
    press(button)
    sleep(SETTLE_S)
    if not front():
        return None
    return changed(second, picture()) > max(1.0, 3 * quiet)


def try_menu(press, picture, front, order=CONFIRMS, say=print, sleep=time.sleep):
    """D-pad first, then the buttons that could confirm, up to the first that does something."""
    result = {"DPAD_DOWN": try_button("DPAD_DOWN", press, picture, front, sleep)}
    say(f"  D-pad down: {words(result['DPAD_DOWN'])}")
    result["DPAD_UP"] = try_button("DPAD_UP", press, picture, front, sleep)
    say(f"  D-pad up: {words(result['DPAD_UP'])}")
    result["confirm"] = None
    for button in order:
        moved = try_button(button, press, picture, front, sleep)
        say(f"  {button}: {words(moved)}")
        if moved:
            result["confirm"] = button
            break
    return result


def words(moved):
    return {True: "THE MENU MOVED", False: "nothing", None: "not pressed or not judged: the game was not in front"}[
        moved
    ]


def candidates(wanted):
    """The button the game's own files point to goes first."""
    first = wanted.get("confirm")
    return tuple(dict.fromkeys(([first] if first else []) + list(CONFIRMS)))


def windows_side(title):
    """Everything that needs Windows: the window, its picture and the list of controllers."""
    import ctypes as ct
    from ctypes import wintypes as wt

    from PIL import ImageGrab

    user = ct.WinDLL("user32")
    user.FindWindowW.restype = user.GetForegroundWindow.restype = wt.HWND
    user.GetAncestor.argtypes, user.GetAncestor.restype = (wt.HWND, wt.UINT), wt.HWND
    user.GetWindowRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))

    class Joy(ct.Structure):
        _fields_ = [(k, wt.DWORD) for k in "size flags x y z r u v buttons held pov r1 r2".split()]

    class Caps(ct.Structure):
        _fields_ = [("vendor", wt.WORD), ("product", wt.WORD), ("rest", ct.c_byte * 724)]

    winmm = ct.WinDLL("winmm")

    def joys():
        found = {}
        for slot in range(16):
            state, caps = Joy(), Caps()
            state.size, state.flags = ct.sizeof(state), 255
            if winmm.joyGetPosEx(slot, ct.byref(state)) == 0:
                winmm.joyGetDevCapsW(slot, ct.byref(caps), ct.sizeof(caps))
                found[slot] = (caps.vendor, caps.product, (state.x >> 13, state.y >> 13, state.buttons, state.pov))
        return found

    def window():
        return user.FindWindowW(None, title)

    def picture():
        rect = wt.RECT()
        user.GetWindowRect(window(), ct.byref(rect))
        return ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom), all_screens=True)

    def front():
        hwnd = window()
        return bool(hwnd) and user.GetForegroundWindow() == hwnd

    return SimpleNamespace(joys=joys, window=window, picture=picture, front=front)


def make_press(gov, clock=time.monotonic, sleep=time.sleep):
    from aether.control.intent import GamepadFrame, IntentPacket, Source

    seq = [0]

    def press(button):
        seq[0] += 1
        frames = (GamepadFrame(buttons=frozenset({button})),) * round(HOLD_S * 120) + (GamepadFrame.neutral(),)
        packet = IntentPacket(seq=seq[0], source=Source.PLAYER, created_at=clock(), ttl_ms=500, frames=frames,
                              frame_dt_ms=1000 / 120, note=f"menu check {button}")  # fmt: skip
        gov.handle("intent", packet.to_dict())
        end = clock() + HOLD_S + 0.1
        while clock() < end:
            gov.tick()
            sleep(1 / 240)
        gov.tick()

    return press


def wait_for(condition, seconds, line):
    print(line, flush=True)
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.2)
    return False


def player_check(win, seconds=30):
    """The player's own controller, while the AI's pad sits neutral: does the game still follow it?"""
    before, start = win.picture(), {slot: joy for slot, joy in win.joys().items() if joy[1] in (0x0CE6, 0x0DF2)}
    if not start:
        return "no DualSense connected"

    def touched():
        return any(joy[2] != start[slot][2] for slot, joy in win.joys().items() if slot in start)

    if not wait_for(touched, seconds, "Now press down on the DualSense's D-pad, with the game in front."):
        return "NOT TESTED: no press seen from the DualSense"
    time.sleep(SETTLE_S)
    return "THE MENU MOVED" if changed(before, win.picture()) > 1.0 else "nothing: the game does not follow it"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--folder", required=True)
    parser.add_argument("--title", default="Metal Gear Solid PC", help="the game's window title")
    parser.add_argument("--pad", choices=ai_pad.KINDS)
    args = parser.parse_args(argv)
    print("== 1 of 4 · the game's own files")
    wanted = read_files(args.folder)
    if sys.platform != "win32":
        print("The rest needs Windows.")
        return 0
    win = windows_side(args.title)
    print("== 2 of 4 · controllers")
    if not args.pad:
        show_controllers(win)
        print("Read only. Add --pad x360 or --pad ds4 to try one.")
        return 0
    if win.window():
        print("The game is already running. Close it first: it only takes controllers it finds when it starts.")
        return 1

    from aether.control.adapters import VGamepadAdapter
    from aether.control.governor import Governor
    from aether.control.motor import MotorModel
    from aether.control.policy import GovernorConfig
    from aether.control.safety import KillSwitch

    no_log = SimpleNamespace(append=lambda *a, **k: None, close=lambda: None)
    gov = Governor(GovernorConfig(), MotorModel(), VGamepadAdapter(args.pad), no_log, KillSwitch(), win.front)
    try:
        gov.tick()  # neutral
        time.sleep(1)
        show_controllers(win)
        if not wait_for(win.window, 300, "Start the game now, from its own shortcut. Waiting for its window."):
            print("No game window in 5 minutes.")
            return 1
        input("== 3 of 4 · when the title menu shows, press Enter here, then put the game in front. ")
        if not wait_for(win.front, 60, "Waiting for the game to be in front. Leave everything alone after that."):
            print("The game did not come to the front.")
            return 1
        time.sleep(2)
        found = try_menu(make_press(gov), win.picture, win.front, candidates(wanted.get(args.pad, {})))
        print("== 4 of 4 · your own controller")
        own = player_check(win) if win.front() else "NOT TESTED: the game was not in front"
        reads = any(found[name] for name in ("DPAD_DOWN", "DPAD_UP", "confirm"))
        print("\n== RESULT")
        print(f"  the game follows the {args.pad} pad: {'YES' if reads else 'NO'}")
        print(f"  confirm button: {found['confirm'] or 'none found'}")
        print(f"  the DualSense beside it: {own}")
        return 0
    except KeyboardInterrupt:
        print("\nStopped.")
        return 1
    finally:
        gov.close()  # neutral; the pad leaves with this process


def show_controllers(win):
    for slot, (vendor, product, _) in win.joys().items():
        print(f"  joystick slot {slot}: {vendor:04X}:{product:04X} {SONY.get(product, '') if vendor == 0x054C else ''}")


if __name__ == "__main__":
    sys.exit(main())
