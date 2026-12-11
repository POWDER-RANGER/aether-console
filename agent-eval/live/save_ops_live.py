"""LIVE driver for save / load / new game on the stock game window. WRITTEN, NOT EXECUTED (2026-12-11): it has never
sent a key. Everything it knows about the menus comes from menu_state.py and save_ops.py; see engineering/SAVE-OPS.md
for what was and was not seen live.

    python save_ops_live.py classify <frame.png>            offline: print the menu state of a saved frame
    python save_ops_live.py plan-save "bot dock 1"          offline: print the steps
    python save_ops_live.py plan-load "bot dock 1"          offline: print the row and the steps
    python save_ops_live.py save "bot dock 1" --go          LIVE: saves from the running game
    python save_ops_live.py load "bot dock 1" --go          LIVE: loads a save through the pause menu
    python save_ops_live.py new --go --close                LIVE: KILLS the running game, relaunches, taps EAST to the first area
    python save_ops_live.py new --go --menu                 LIVE: quit to the main menu from the running game (UNVERIFIED), then EAST

Input goes only through KeyboardMouseAdapter + LatchedOutput (armed first, the game window found with
game_target.get('stock') and brought to the front), the same path as nav_runner.py. Extra keys are mapped as in the
helper menu.py: BACK = 27 (Escape), NORTH = 8 (Backspace), START = 13 (Return); typed characters are mapped onto spare
button names for the session. Every step is checked against the screen (menu_state); a mismatch stops the run, backs
out with BACK (never a confirm) and saves the last frame under ~/Aether-evidence/save-ops (outside the repo).

Safety: new_game(via="relaunch") CLOSES THE RUNNING GAME (WM_CLOSE to every stock-exe window, then kill after 8 s) and
discards unsaved progress. It refuses unless the caller passes allow_close=True (CLI: --close in addition to --go); the
person must have said so. The owner's saves (save_ops.PROTECTED_NAMES) are never overwritten or deleted; bot saves start with "bot ";
the protected files (size and modification time) are snapshotted before and after a save; a changed, deleted or new
protected file is reported as FAILED. A save whose file appeared but whose closing BACK did not reach play is reported
ok with a note (the save happened; the pause menu state is UNVERIFIED).
"""

import json
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src"), str(HERE.parent.parent / "scripts")]

import menu_state as ms  # noqa: E402
import save_ops as so  # noqa: E402

STOP = HERE / "dock_runner.stop"
EVIDENCE = Path.home() / "Aether-evidence" / "save-ops"
DOCK_STAGE = "s00a"
SAVE_VERIFY_S = 6.0  # wait for the save file to appear after the last step


@dataclass
class SaveResult:
    ok: bool
    name: str
    why: str = ""
    file: str | None = None
    plan: object = None
    protected_changed: list = field(default_factory=list)


@dataclass
class LoadResult:
    ok: bool
    name: str
    row: int | None = None
    why: str = ""
    stage: str | None = None
    plan: object = None


@dataclass
class NewGameResult:
    ok: bool
    why: str = ""
    hwnd: int | None = None
    taps: int = 0
    seconds: float = 0.0
    stage: str | None = None


class Session:
    """One armed input session on the stock window. Use as a context manager; it neutralises on exit."""

    def __init__(self, h, extra_vks=None, stop_file=STOP, evidence=EVIDENCE):
        self.h = int(h)
        self.extra = dict(extra_vks or {})
        self.stop_file = Path(stop_file)
        self.evidence = Path(evidence)
        self.target = self.out = self.adapter = None
        self.last_frame = None

    def __enter__(self):
        from game_target import get as get_target
        from game_target import keymap
        from mgs_intel import load_intel
        from output_guard import LatchedOutput
        from winfocus import bring_to_front, u

        from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

        self.target = get_target("stock")
        if not bring_to_front(self.h, 3.0):
            raise RuntimeError("could not bring the game window to the front")
        _, keys, _, _ = load_intel()
        keys = dict(keymap(keys, self.target))
        keys.update(so.SPECIAL_VK)  # START = Return, BACK = Escape, NORTH = Backspace (as in menu.py)
        keys.update(self.extra)  # spare buttons re-mapped to typed characters
        self._focused = lambda: u.GetForegroundWindow() == self.h
        self.adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()), (), ()), focus=self._focused)
        self.out = LatchedOutput(self.adapter, self._focused)
        self.out.arm("save_ops_live")
        return self

    def __exit__(self, *exc):
        for fn in (lambda: self.out and self.out.stop("exit"), lambda: self.adapter and self.adapter.close()):
            try:
                fn()
            except Exception:  # noqa: BLE001 - release everything even if one step fails
                pass
        return False

    def press(self, button, hold_s=0.08):
        from aether.control.intent import GamepadFrame

        ok = self.out.apply(GamepadFrame(buttons=frozenset({button})))
        time.sleep(hold_s)
        self.out.neutral()
        return ok

    def grab(self):
        try:
            self.last_frame = self.target.frame(self.h)
        except (RuntimeError, OSError):  # not visible / not in front: read as unknown, never as another app's pixels
            self.last_frame = None
        return self.last_frame

    def abort(self):
        if self.stop_file.exists():
            return "stop_file"
        if not self._focused():
            return "focus_loss"
        return False

    def keep_frame(self, tag):
        if self.last_frame is None:
            return None
        self.evidence.mkdir(parents=True, exist_ok=True)
        p = self.evidence / f"{time.strftime('%Y%m%dT%H%M%S')}-{tag}.png"
        self.last_frame.save(p)
        return str(p)

    def run(self, steps, until=None):
        res = so.run_plan(
            steps,
            self.press,
            self.grab,
            time.sleep,
            time.monotonic,
            classify=ms.read_menu,
            abort=self.abort,
            until=until,
        )
        if not res.ok:
            res.why += f" [frame: {self.keep_frame('mismatch')}]"
        return res


def game_dir():
    """The stock install folder, taken from game_target (the one place that knows the path)."""
    from game_target import STOCK_EXE

    return Path(STOCK_EXE).parent


def saved_games_dir():
    return game_dir() / "SavedGames"


def _snapshot(d):
    out = {}
    for n, m, s in so.list_saves(d):
        if so.is_protected(n):
            out[n.casefold()] = (m, s)
    return out


def _protected_changes(before, after):
    """Protected files that changed, were deleted/renamed away, or appeared."""
    return sorted([n for n in before if after.get(n) != before[n]] + [n for n in after if n not in before])


def _verify_file(d, name, t_start, res, note=""):
    """Wait for a file of exactly this name with the right size; a SaveResult either way."""
    end = time.monotonic() + SAVE_VERIFY_S
    while time.monotonic() < end:
        for n, m, size in so.list_saves(d):
            if n.casefold() == name.casefold() and m >= t_start - 2:
                if size != so.SAVE_FILE_BYTES:
                    return SaveResult(
                        False, name, f"file {n!r} has {size} bytes, expected {so.SAVE_FILE_BYTES}", n, res
                    )
                return SaveResult(True, name, "saved" + note, n, res)
        time.sleep(0.3)
    new = [n for n, m, _s in so.list_saves(d) if m >= t_start - 2]
    return SaveResult(False, name, f"no file named {name!r} appeared; new files: {new}", None, res)


def save_game(h, name=None, allow_any_name=False, savedir=None, stem="dock", evidence=EVIDENCE):
    """Save the running game from the pause menu under `name` (default: next free 'bot <stem> N')."""
    d = Path(savedir) if savedir else saved_games_dir()
    names = so.existing_names(d)
    name = name or so.default_save_name(names, stem)
    if not allow_any_name and not name.startswith(so.DEFAULT_PREFIX):
        return SaveResult(False, name, f"bot saves must start with {so.DEFAULT_PREFIX!r}")
    try:
        plan = so.plan_save(name, names)  # refuses an existing or protected name
    except so.SaveOpsError as e:
        return SaveResult(False, name, str(e))
    mapping, steps = so.assign_keys(plan)
    before = _snapshot(d)
    t_start = time.time()
    try:
        with Session(h, mapping, evidence=evidence) as s:
            first = ms.read_menu(s.grab())
            if first.state not in ("play", "pause_menu"):
                return SaveResult(
                    False, name, f"start screen is {first.state}, not play or pause_menu; nothing pressed"
                )
            if first.state == "pause_menu":
                if first.row != 0:
                    return SaveResult(
                        False, name, "pause menu is open with the highlight not on Continue; nothing pressed"
                    )
                plan = so.plan_save(name, names, start="pause_menu")
                _m, steps = so.assign_keys(
                    plan
                )  # same characters in the same order: the installed mapping is unchanged
            res = s.run(steps)
    except RuntimeError as e:  # e.g. the window could not be brought to the front: nothing was pressed
        return SaveResult(False, name, f"session failed: {e}")
    changed = _protected_changes(before, _snapshot(d))
    if changed:
        return SaveResult(
            False, name, "FAILED: protected save files changed: " + ", ".join(changed), None, res, changed
        )
    if res.ok:
        return _verify_file(d, name, t_start, res)
    if res.done >= res.total - 1:
        # only the closing BACK (pause menu -> play) failed: the save itself may have happened, so look for the file
        out = _verify_file(d, name, t_start, res, "; pause menu did not close: " + res.why)
        if out.ok:
            return out
    return SaveResult(False, name, res.why, None, res)


def _wait_play(s, tele, budget_s, want_stage=None):
    """Wait for a stable play screen with life > 0 (telemetry); True/False and the last stage seen."""
    end = time.monotonic() + budget_s
    stable, stage = 0, None
    while time.monotonic() < end:
        why = s.abort()
        if why:
            return False, stage, why
        r = ms.read_menu(s.grab())
        gs = tele.read() if tele else None
        stage = getattr(gs, "stage", None)
        alive = gs is not None and (gs.life or 0) > 0
        if r.state == "play" and alive and (want_stage is None or stage == want_stage):
            stable += 1
            if stable >= 3:
                return True, stage, "play"
        else:
            stable = 0
        time.sleep(0.25)
    return False, stage, "timeout"


def load_save(h, name, savedir=None, budget_s=60.0, evidence=EVIDENCE):
    """Load the save `name` through pause menu -> Load game. UNVERIFIED end to end: the Load game list was never seen."""
    d = Path(savedir) if savedir else saved_games_dir()
    try:
        row = so.row_for(name, d)
    except so.SaveNotFound:
        return LoadResult(False, name, None, "no such save file")
    try:
        plan = so.plan_load(row)
    except so.SaveOpsError as e:  # e.g. a row past the last visible slot: scrolling was never seen
        return LoadResult(False, name, row, str(e))
    try:
        from telemetry import open_for_window

        tele, tele_close = open_for_window(h)
    except (ValueError, OSError, ImportError):
        tele = tele_close = None  # the screen check still runs; the stage check is skipped
    try:
        with Session(h, {}, evidence=evidence) as s:
            first = ms.read_menu(s.grab())
            if first.state not in ("play", "pause_menu"):
                return LoadResult(False, name, row, f"start screen is {first.state}; nothing pressed")
            if first.state == "pause_menu":
                if first.row != 0:
                    return LoadResult(False, name, row, "pause menu open, highlight not on Continue; nothing pressed")
                plan = so.plan_load(row, start="pause_menu")
            res = s.run(plan)
            if not res.ok:
                return LoadResult(False, name, row, res.why, None, res)
            ok, stage, why = _wait_play(s, tele, budget_s)
            if not ok:
                s.keep_frame("load-not-playing")
            return LoadResult(
                ok,
                name,
                row,
                why if not ok else "loaded (screen and life read); a person confirms the scene",
                stage,
                res,
            )
    except RuntimeError as e:  # the window could not be brought to the front: nothing was pressed
        return LoadResult(False, name, row, f"session failed: {e}")
    finally:
        if tele_close:
            tele_close()


def _close_game():
    import ctypes as c

    import psutil
    from game_target import STOCK_EXE
    from winfocus import u

    exe_name = Path(STOCK_EXE).name.lower()
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() != exe_name:
            continue
        found = []

        @c.WINFUNCTYPE(c.c_bool, c.c_void_p, c.c_void_p)
        def visit(hw, _lp, pid=p.pid, found=found):
            q = c.c_ulong()
            u.GetWindowThreadProcessId(hw, c.byref(q))
            if q.value == pid:
                found.append(hw)
            return True

        u.EnumWindows(visit, 0)
        for hw in found:
            u.PostMessageW(hw, 0x0010, 0, 0)  # WM_CLOSE
        try:
            psutil.Process(p.pid).wait(8)
        except psutil.TimeoutExpired:
            psutil.Process(p.pid).kill()


def new_game(h=None, via="relaunch", budget_s=240.0, evidence=EVIDENCE, allow_close=False):
    """Start a new game. via="relaunch" (the path logged as working 9 times in reset.jsonl): KILLS THE RUNNING GAME (WM_CLOSE,
    then kill after 8 s; unsaved progress is lost), starts it again, taps EAST until telemetry says stage s00a with life > 0
    and the screen reads play twice in a row. Returns the NEW window handle in the result. It refuses unless allow_close=True
    (the person must have said the running game may be closed); the refusal touches nothing.
    via="menu": quit to the main menu from the running game (UNVERIFIED), answer the exit prompt with No, then the same;
    nothing is killed."""
    if via == "relaunch" and not allow_close:
        return NewGameResult(
            False, "refusing to close the running game: pass allow_close=True (it discards unsaved progress)"
        )
    from game_target import STOCK_EXE
    from game_target import get as get_target

    target = get_target("stock")
    t0 = time.monotonic()
    if via == "relaunch":
        _close_game()
        subprocess.Popen([str(STOCK_EXE)], cwd=str(game_dir()))
        h = None
        for _ in range(60):
            try:
                h = target.find()
                break
            except (Exception, SystemExit):  # noqa: BLE001 - the window is not up yet
                time.sleep(0.5)
        if not h:
            return NewGameResult(False, "game window did not appear", None)
        plan = so.plan_new_game("launch")
    elif via == "menu":
        if h is None:
            h = target.find()
        plan = so.plan_new_game("play")
    else:
        return NewGameResult(False, f"unknown via {via!r}", h)
    from telemetry import open_for_window

    tele = tele_close = None
    for _ in range(40):
        try:
            tele, tele_close = open_for_window(h)
            break
        except (ValueError, OSError):
            time.sleep(0.5)
    taps = {"n": 0}
    seen = {"stage": None, "stable": 0}

    def until(step, reading):
        taps["n"] += 1
        gs = tele.read() if tele else None
        seen["stage"] = getattr(gs, "stage", None)
        good = reading.state == "play" and gs is not None and gs.stage == DOCK_STAGE and (gs.life or 0) > 0
        seen["stable"] = seen["stable"] + 1 if good else 0
        return seen["stable"] >= 2

    steps = [
        so.Step(st.button, st.expect, min(st.timeout_s, budget_s)) if st.button.startswith("REPEAT") else st
        for st in plan
    ]
    try:
        try:
            with Session(h, {}, evidence=evidence) as s:
                res = s.run(steps, until=until)
        except RuntimeError as e:
            return NewGameResult(False, f"session failed: {e}", h)
        return NewGameResult(
            res.ok,
            res.why if not res.ok else "first area reached (telemetry); a person confirms",
            h,
            taps["n"],
            round(time.monotonic() - t0, 1),
            seen["stage"],
        )
    finally:
        if tele_close:
            tele_close()


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    usage = "usage: save_ops_live.py classify <png> | plan-save <name> | plan-load <name> | save <name> --go | load <name> --go | new --go (--close | --menu)"
    if cmd in ("classify", "plan-save", "plan-load", "save", "load") and (len(argv) < 3 or argv[2].startswith("--")):
        print(usage)
        return 2
    if cmd not in ("classify", "plan-save", "plan-load", "save", "load", "new"):
        print(usage)
        return 2
    d = saved_games_dir()
    if cmd == "classify":
        from PIL import Image

        print(json.dumps(ms.read_menu(Image.open(argv[2])).__dict__))
        return 0
    if cmd == "plan-save":
        name = argv[2]
        steps = so.plan_save(name, so.existing_names(d))
        print(json.dumps([list(x) for x in steps]))
        return 0
    if cmd == "plan-load":
        row = so.row_for(argv[2], d)
        print(json.dumps({"row": row, "steps": [list(x) for x in so.plan_load(row)]}))
        return 0
    if "--go" not in argv:
        print("refusing to send keys without --go")
        return 2
    from game_target import get as get_target

    if cmd == "new":
        via = "menu" if "--menu" in argv else "relaunch"
        if via == "relaunch" and "--close" not in argv:
            print(
                "refusing: 'new' relaunch KILLS the running game and discards unsaved progress; add --close to allow it"
            )
            return 2
        r = new_game(None, via=via, allow_close=True)
    else:
        h = get_target("stock").find()
        r = save_game(h, argv[2]) if cmd == "save" else load_save(h, argv[2])
    print(r)
    return 0 if r.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
