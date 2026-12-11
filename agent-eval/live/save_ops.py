"""Save / load / new-game plans for the stock game window. PURE: no key sends, no clock reads, no file writes.

A plan is a list of Step(button, expect, timeout_s):
  button     a GamepadFrame button name (DPAD_UP / DPAD_DOWN / START / BACK / NORTH ...) or a token:
             "KEY:<c>"     type one character (a-z, 0-9, space); save_ops_live maps it to a spare button
             "REPEAT:EAST" tap EAST every few tenths of a second until the run_plan `until` callback says done (REQUIRED:
                           run_plan refuses a REPEAT step without it) or the timeout runs out
  expect     the menu state wanted AFTER the press, in menu_state.matches() grammar: "pause_menu@2",
             "save_list@0", "a|b" (any of), "load_list@3". save_list and name_entry are one screen.
  timeout_s  how long to wait for that state before the step counts as failed.
A failed step means: back out with BACK and report; never keep pressing on a screen that is not the expected one.

Hard rules (tested):
  - plan_save refuses a name that already exists, case-insensitively, unless allow_overwrite=True, and refuses the
    owner's own saves (PROTECTED_NAMES) even then.
  - names are lower case letters, digits and single spaces only (the name field has no shift key: measured, "no shift
    = lowercase"), at most MAX_NAME_LEN characters (UNVERIFIED limit of the game).
  - the live driver's default names start with "bot ".
run_plan() executes a plan against injected press/grab/sleep/now callables so the whole flow is testable without the
game (SYNTHETIC tests) and driven by save_ops_live.py in the live game.

Evidence (see engineering/SAVE-OPS.md): the pause menu -> Save game -> name -> Return -> back in the pause menu path is
PARTIALLY VERIFIED (observed live and in a human recording, 2026-12-10/11). Everything about LOAD GAME and the main menu
is UNVERIFIED: no frame of a load list or of the main menu has been captured.
"""

from __future__ import annotations

import re
from collections import namedtuple
from dataclasses import dataclass, field
from pathlib import Path

import menu_state as ms

Step = namedtuple("Step", "button expect timeout_s")

SAVE_FILE_BYTES = 8192  # measured on the four existing save files
SAVE_LIST_OFFSET = 1  # the SAVE list has the editable new-entry row on top; existing saves start at row 1
LOAD_LIST_OFFSET = 0  # UNVERIFIED: the LOAD list is assumed to have no new-entry row
MAX_LOAD_ROW = ms.LIST_SLOTS - 1  # rows past the last visible slot are refused until scrolling has been seen live
MAX_ROWS = 99  # kept for callers; plan_load now stops at MAX_LOAD_ROW
MAX_NAME_LEN = 24  # UNVERIFIED game limit; the longest default entry seen is 7 characters
CLEAR_PRESSES = 24  # Backspace presses before typing: the default entry is "<area> <letter>" (about 7-22 chars)
DEFAULT_PREFIX = "bot "
# Saves that belong to the owner (their current in-game area saves; change here if the owner's saves change). Never overwritten, never deleted, compared case-insensitively.
PROTECTED_NAMES = frozenset({"armory a", "tank hangar c", "cell a", "cell b"})
NAME_RE = re.compile(r"^[a-z0-9]+( [a-z0-9]+)*$")
# Buttons the live driver may re-map to letters while a name is typed. DPAD_UP/DOWN/RIGHT, START, BACK, NORTH
# (Backspace) are kept: the menu needs them (DPAD_RIGHT picks "No" in a prompt).
SPARE_BUTTONS = (
    "SOUTH",
    "EAST",
    "WEST",
    "LEFT_SHOULDER",
    "RIGHT_SHOULDER",
    "LEFT_THUMB",
    "RIGHT_THUMB",
    "GUIDE",
    "DPAD_LEFT",
)
MAX_DISTINCT_CHARS = len(SPARE_BUTTONS)

# virtual-key codes for the characters a name may hold (Windows VK: letters = ASCII upper, digits = ASCII, space = 0x20)
SPECIAL_VK = {"BACK": 27, "START": 13, "NORTH": 8}


class SaveOpsError(ValueError):
    """A plan cannot be made safely (bad name, existing name, bad row)."""


class SaveNotFound(LookupError):
    """The named save is not in the saved games folder."""


def _key(name: str) -> str:
    return " ".join(str(name).split()).casefold()


def check_name(name: str) -> str:
    """Return the name when it is typeable, else raise SaveOpsError. Names are typed, so the rules are strict."""
    if not isinstance(name, str) or name != name.strip() or "  " in name:
        raise SaveOpsError("name must not have leading, trailing or doubled spaces")
    if not name or len(name) > MAX_NAME_LEN:
        raise SaveOpsError(f"name must be 1..{MAX_NAME_LEN} characters")
    if not NAME_RE.match(name):
        raise SaveOpsError(
            "name may only hold lower case letters, digits and single spaces (no shift key in the field)"
        )
    distinct = len(set(name))
    if distinct > MAX_DISTINCT_CHARS:
        raise SaveOpsError(f"name has {distinct} distinct characters; at most {MAX_DISTINCT_CHARS} can be typed")
    return name


def is_protected(name: str) -> bool:
    return _key(name) in PROTECTED_NAMES


def plan_save(
    name: str,
    existing_names,
    allow_overwrite: bool = False,
    start: str = "play",
    clear_presses: int = CLEAR_PRESSES,
) -> list[Step]:
    """Steps that save the running game under `name` from the pause menu. `start` is "play" or "pause_menu".

    Path (PARTIALLY VERIFIED live): BACK opens the pause menu (cursor on Continue), DOWN x2 reaches Save game, START
    opens the SAVE GAME list with the new-entry row highlighted and editable, Backspace clears the default text,
    letters append, START saves and returns to the pause menu with Save game highlighted. How the pause menu is
    closed again (BACK) is UNVERIFIED. Typed keys are NOT checked one by one (every KEY step expects save_list@0, which
    the screen already shows before the key); a dropped character is only caught afterwards by the file-name check.

    allow_overwrite=True and the name exists: two extra steps answer the overwrite prompt (START -> "overwrite_prompt#yes",
    START -> back in the pause menu). The prompt text appears (VERIFIED, human recording); its default highlight is
    PARTIALLY VERIFIED (that recording only) and the key that moves the highlight and the flow after Yes or No are
    UNVERIFIED; the plan only confirms while the highlight reads Yes and otherwise times out and backs out.
    The live driver never passes allow_overwrite."""
    check_name(name)
    if is_protected(name):
        raise SaveOpsError(f"{name!r} is one of the owner's saves and is never overwritten")
    taken = {_key(n) for n in existing_names}
    if _key(name) in taken and not allow_overwrite:
        raise SaveOpsError(f"a save named {name!r} already exists; pass allow_overwrite=True to replace it")
    if start not in ("play", "pause_menu"):
        raise SaveOpsError("start must be 'play' or 'pause_menu'")
    if not 0 <= int(clear_presses) <= 64:
        raise SaveOpsError("clear_presses must be 0..64")
    steps: list[Step] = []
    if start == "play":
        steps.append(Step("BACK", "pause_menu@0", 2.5))
    steps += [
        Step("DPAD_DOWN", "pause_menu@1", 1.5),
        Step("DPAD_DOWN", "pause_menu@2", 1.5),
        Step("START", "save_list@0", 3.0),
    ]
    steps += [Step("NORTH", "save_list@0", 1.0) for _ in range(int(clear_presses))]
    steps += [Step(f"KEY:{c}", "save_list@0", 1.0) for c in name]
    if _key(name) in taken:  # allow_overwrite is True here
        steps.append(Step("START", "overwrite_prompt#yes", 3.0))
    steps.append(Step("START", "pause_menu@2", 6.0))
    steps.append(Step("BACK", "play", 2.5))
    return steps


def plan_load(row_index: int, start: str = "play") -> list[Step]:
    """Steps that load the save shown at `row_index` (0 = top row) of the LOAD GAME list. ALL UNVERIFIED.

    BACK opens the pause menu, DOWN once reaches Load game (observed: it is the second row), START is assumed to open
    the list, DOWN x row_index walks it (rows 0..9 only; a longer row is refused, scrolling was never seen), START picks it. What follows (a confirmation? a loading screen?) was never seen, so
    the last step accepts loading, play or unknown and the live driver treats any prompt as a reason to back out."""
    row = int(row_index)
    if not 0 <= row <= MAX_LOAD_ROW:
        raise SaveOpsError(
            f"row_index must be 0..{MAX_LOAD_ROW}: scrolling of a list over {ms.LIST_SLOTS} saves was never seen, so a "
            "row past the last slot cannot be checked and is refused (UNVERIFIED)"
        )
    if start not in ("play", "pause_menu"):
        raise SaveOpsError("start must be 'play' or 'pause_menu'")
    steps: list[Step] = []
    if start == "play":
        steps.append(Step("BACK", "pause_menu@0", 2.5))
    steps += [
        Step("DPAD_DOWN", "pause_menu@1", 1.5),
        Step("START", "load_list@0", 3.0),
    ]
    steps += [Step("DPAD_DOWN", f"load_list@{i}", 1.5) for i in range(1, row + 1)]
    steps.append(Step("START", "loading|play|unknown", 30.0))
    return steps


def plan_new_game(start: str = "launch") -> list[Step]:
    """Steps that start a new game.

    "launch": the game was just started (the live driver relaunches it). VERIFIED by 9 logged launches in
    reset.jsonl: tapping EAST (Space) continuously from launch reaches the first area in 20-126 s, no menu is read
    on the way. The wait for the area itself is decided by telemetry (stage s00a, life > 0), not by a menu state, because
    a cutscene or codec screen reads as "play" here. Because of that, run_plan REFUSES any REPEAT step when no `until`
    callback is supplied (nothing is pressed): the menu state alone would end the wait on the first splash frame.
    "pause_menu" / "play": quit to the main menu from a running game, answer the save-before-exit prompt with No,
    then tap EAST. UNVERIFIED end to end: the quit row and the prompt were seen, the main menu behind them never
    was. Prefer "launch"."""
    tap = Step("REPEAT:EAST", "play", 240.0)
    if start == "launch":
        return [tap]
    if start not in ("play", "pause_menu"):
        raise SaveOpsError("start must be 'launch', 'play' or 'pause_menu'")
    steps: list[Step] = []
    if start == "play":
        steps.append(Step("BACK", "pause_menu@0", 2.5))
    steps += [Step("DPAD_DOWN", f"pause_menu@{i}", 1.5) for i in range(1, ms.PAUSE_SLOTS)]
    steps += [
        Step("START", "exit_prompt", 3.0),  # "Do you want to save current game data before exit?" Yes / No (seen live)
        Step("DPAD_RIGHT", "exit_prompt#no", 1.5),  # moves the highlight to No (UNVERIFIED which key)
        Step("START", "main_menu|loading|unknown|play", 15.0),
        tap,
    ]
    return steps


# --- the saved games folder ------------------------------------------------------------------------------------


def _is_stray(name: str) -> bool:
    """Files Windows or a tool drops in a folder; the game does not list them (assumption, UNVERIFIED), so they must not
    shift the row index. Any other file is counted as a save: keep the folder free of other files."""
    return name.startswith(".") or name.casefold() in ("desktop.ini", "thumbs.db")


def list_saves(savedgames_dir) -> list[tuple[str, float, int]]:
    """[(name, mtime, size)] newest first, the order the game lists them (measured: modification time, newest first)."""
    d = Path(savedgames_dir)
    rows = []
    for p in d.iterdir():
        if p.is_file() and not _is_stray(p.name):
            st = p.stat()
            rows.append((p.name, st.st_mtime, st.st_size))
    rows.sort(key=lambda r: (-r[1], r[0].casefold()))
    return rows


def row_for(save_name: str, savedgames_dir) -> int:
    """Index of `save_name` in the load list (0 = newest by modification time). Raises SaveNotFound when missing.

    Row indexes shift whenever a save is written, so call this right before a load, never cache it. On the SAVE list the
    same save sits SAVE_LIST_OFFSET rows lower (the new-entry row is on top)."""
    want = _key(save_name)
    for i, (name, _mtime, _size) in enumerate(list_saves(savedgames_dir)):
        if _key(name) == want:
            return i
    raise SaveNotFound(save_name)


def existing_names(savedgames_dir) -> list[str]:
    return [n for n, _m, _s in list_saves(savedgames_dir)]


def default_save_name(existing, stem: str = "dock", prefix: str = DEFAULT_PREFIX) -> str:
    """'bot dock 1', 'bot dock 2', ... the first one not in `existing` (case-insensitive)."""
    taken = {_key(n) for n in existing}
    stem = re.sub(r"[^a-z0-9 ]", "", str(stem).lower()).strip() or "save"
    for i in range(1, 1000):
        cand = f"{prefix}{stem} {i}"
        if _key(cand) in taken:
            continue
        try:
            return check_name(cand)
        except SaveOpsError:  # e.g. 'bot dock 123' has too many distinct characters to type: try the next number
            continue
    raise SaveOpsError("no free default name")


# --- typed characters -> spare buttons -------------------------------------------------------------------------


def vk_for_char(c: str) -> int:
    if c == " ":
        return 0x20
    if "a" <= c <= "z":
        return ord(c.upper())
    if "0" <= c <= "9":
        return ord(c)
    raise SaveOpsError(f"cannot type {c!r}")


def assign_keys(steps) -> tuple[dict[str, int], list[Step]]:
    """Map each distinct typed character to a spare gamepad button name.

    Returns ({button: virtual_key}, steps with every "KEY:<c>" replaced by that button). The mapping must be installed in
    the KeyboardMouseAdapter for the session; the game's own bindings of those buttons are not needed while a name is typed."""
    chars = []
    for s in steps:
        if s.button.startswith("KEY:"):
            c = s.button[4:]
            if c not in chars:
                chars.append(c)
    if len(chars) > MAX_DISTINCT_CHARS:
        raise SaveOpsError("too many distinct characters to type")
    table = {c: SPARE_BUTTONS[i] for i, c in enumerate(chars)}
    mapping = {table[c]: vk_for_char(c) for c in chars}
    out = [Step(table[s.button[4:]], s.expect, s.timeout_s) if s.button.startswith("KEY:") else s for s in steps]
    return mapping, out


# --- executing a plan --------------------------------------------------------------------------------------------


@dataclass
class PlanResult:
    ok: bool
    done: int  # steps completed
    total: int
    why: str = ""
    state: str | None = None  # last state read
    trace: list = field(default_factory=list)  # (index, button, state, row, matched)
    backed_out: bool = False


STABLE_READS = 2  # consecutive matching readings before a step counts (a frame can lag the key by one frame)
POLL_S = 0.12
SETTLE_S = 0.25  # pause after a key before the first reading


def run_plan(
    steps,
    press,
    grab,
    sleep,
    now,
    classify=ms.read_menu,
    tap_s=0.08,
    repeat_gap_s=0.24,
    abort=None,
    back_out=True,
    until=None,
):
    """Run steps with injected IO. Never raises on a screen mismatch: it backs out and says why.

    press(button, hold_s) -> bool   delivers one tap (False = refused: focus lost / latched), then releases
    grab() -> frame                 the newest normalised 800x600 frame
    sleep(s), now() -> float        injected so no clock is read here
    abort() -> bool | str           optional stop check (stop file, focus); a truthy value ends the run
    classify(frame, expect_hint)    defaults to menu_state.read_menu (a None or broken frame reads as unknown)
    until(step, reading) -> bool    when a REPEAT step is done (telemetry decides in the live driver); REQUIRED for REPEAT
    A step succeeds when matches(expect, reading) holds on STABLE_READS consecutive readings before its timeout.
    Safety: an overwrite or exit prompt that the step does not expect is answered by backing out, never by confirming. When
    the step expects that prompt but another highlight, the run keeps polling (the highlight can lag a frame) and only
    fails at the timeout."""
    steps = list(steps)
    trace: list = []
    last = None

    def read(expect_hint=None):
        nonlocal last
        try:
            r = classify(grab(), expect_hint)
        except Exception:  # noqa: BLE001 - a broken frame or classifier reads as unknown, never crashes mid-run
            r = None
        if not isinstance(r, ms.MenuReading):
            r = ms.MenuReading("unknown", why="classifier returned no reading")
        last = r
        return r

    def finish(ok, done, why, backed=False):
        return PlanResult(ok, done, len(steps), why, last.state if last else None, trace, backed)

    def bail(done, why):
        backed = False
        if back_out:
            backed = _back_out(press, grab, sleep, classify, tap_s)
        return finish(False, done, why, backed)

    # validate the whole plan before the first key: a bad expectation or an unguarded REPEAT must not fail mid-run
    for i, st in enumerate(steps):
        try:
            ms.validate_expect(st.expect)
        except ValueError as e:
            return finish(False, 0, f"step {i}: bad expectation, nothing pressed: {e}")
        if str(st.button).startswith("REPEAT:") and until is None:
            return finish(False, 0, f"step {i}: REPEAT needs an `until` callback (telemetry); nothing pressed")

    for i, st in enumerate(steps):
        if abort:
            why = abort()
            if why:
                return bail(i, f"aborted before step {i}: {why}")
        hint = None
        for alt in str(st.expect).split("|"):
            base = alt.partition("#")[0].partition("@")[0]
            if base in ("save_list", "load_list"):
                hint = base
        expected_states = set()
        for alt in str(st.expect).split("|"):
            base = alt.partition("#")[0].partition("@")[0]
            expected_states |= ms.EQUIVALENT.get(base, {base})
        t0 = now()
        deadline = t0 + float(st.timeout_s)
        repeat = st.button.startswith("REPEAT:")
        button = st.button.partition(":")[2] if repeat else st.button
        if not repeat:
            if not press(button, tap_s):
                return bail(i, f"step {i}: key {button} refused (focus or latch)")
            sleep(SETTLE_S)
        hits = 0
        while True:
            if abort:
                why = abort()
                if why:
                    return bail(i, f"aborted during step {i}: {why}")
            if repeat:
                if not press(button, tap_s):
                    return bail(i, f"step {i}: key {button} refused (focus or latch)")
                sleep(repeat_gap_s)
            r = read(hint)
            ok = bool(until(st, r)) if (repeat and until) else ms.matches(st.expect, r)
            trace.append((i, st.button, r.state, r.row, ok))
            if r.state in ("overwrite_prompt", "exit_prompt") and r.state not in expected_states:
                return bail(i, f"step {i}: unexpected {r.state} (highlight {r.choice}); not confirmed, backing out")
            hits = hits + 1 if ok else 0
            if hits >= (1 if repeat else STABLE_READS):
                break
            if now() >= deadline:
                return bail(i, f"step {i} ({st.button}): wanted {st.expect!r}, saw {r.state}@{r.row}")
            if not repeat:
                sleep(POLL_S)
    return finish(True, len(steps), "plan complete")


def _back_out(press, grab, sleep, classify, tap_s) -> bool:
    """Press BACK until the screen reads play (at most 4 times). Never presses START/confirm. True when play was reached."""
    for _ in range(4):
        r = classify(grab(), None)
        if r.state == "play":
            return True
        if not press("BACK", tap_s):
            return False
        sleep(0.6)
    return classify(grab(), None).state == "play"
