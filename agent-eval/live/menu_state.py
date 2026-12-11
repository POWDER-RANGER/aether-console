"""Menu recognition for the stock game window from a normalised 800x600 frame. PURE: pixels in, a label out.
No OCR, no I/O, no clock, no key sends. numpy only (PIL is only used to resize a frame that is not 800x600).

States returned by classify_menu():
    play, pause_menu, save_list, load_list, main_menu, name_entry, overwrite_prompt, exit_prompt, loading, unknown

What each one is made of (calibrated on real 800x600 frames from the game, kept OUTSIDE the repo):
  - the highlight bar is a flat teal (about r74 g199 b165); the other menu rows are flat near-black bars;
  - pause menu: six rows, x about 203..599, 23 px tall, one every 40 px starting at y=101 (Continue, Load game,
    Save game, Video/sound options, Controller options, Quit to main menu), the highlight is one of them;
  - save/load list: wide rows, x about 56..744, same y grid, ten slots, the highlight is one of them, a white
    title near the top;
  - overwrite prompt: a flat grey panel (about rgb 31) over the list with a teal Yes or No button;
  - exit prompt ("save current game data before exit?", seen after Quit to main menu): the same panel and buttons
    over the game scene, no list behind it. Not in the original state set; it is returned as its own label;
  - loading: a (nearly) black frame.
Evidence labels (see engineering/SAVE-OPS.md):
  - pause_menu, save_list, overwrite_prompt geometry: PARTIALLY VERIFIED (calibrated on real frames, one recording
    session, one build; tests here are SYNTHETIC).
  - load_list vs save_list (title glyph test), name_entry (edit cursor), main_menu, loading: UNVERIFIED (no real
    frame of a load list or of the main menu has been captured yet; main_menu is a geometry guess).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

STATES = (
    "play",
    "pause_menu",
    "save_list",
    "load_list",
    "main_menu",
    "name_entry",
    "overwrite_prompt",
    "exit_prompt",
    "loading",
    "unknown",
)
FRAME = (800, 600)  # (width, height)
SLOT_TOP = 101  # y of the first row bar
SLOT_PITCH = 40
SLOT_H = 23
LIST_SLOTS = 10
PAUSE_SLOTS = 6
PAUSE_ROWS = ("Continue", "Load game", "Save game", "Video/sound options", "Controller options", "Quit to main menu")

# state families that the plan steps treat as the same screen (the list with its edit cursor is the same screen)
EQUIVALENT = {"save_list": {"save_list", "name_entry"}, "name_entry": {"save_list", "name_entry"}}


@dataclass(frozen=True)
class MenuReading:
    state: str
    row: int | None = None  # highlighted row index (pause_menu / lists)
    choice: str | None = None  # overwrite prompt: "yes" or "no" (the highlighted button)
    why: str = ""


def as_array(frame) -> np.ndarray:
    """RGB uint8 H x W x 3 at 800x600 from a PIL image or an ndarray (resized with PIL when needed)."""
    if hasattr(frame, "convert"):
        frame = frame.convert("RGB")
        if frame.size != FRAME:
            frame = frame.resize(FRAME)
        return np.asarray(frame)
    a = np.asarray(frame)
    if a.ndim != 3 or a.shape[2] < 3:
        raise ValueError("frame must be H x W x 3")
    a = a[..., :3]
    if a.dtype != np.uint8:
        if a.dtype.kind == "f":  # a 0..1 float frame is scaled, a 0..255 float frame is kept
            if not np.isfinite(a).all():
                raise ValueError("float frame holds NaN or inf")
            a = a * 255.0 if a.size and a.max() <= 1.0 else a
        elif a.dtype.kind not in "iu":
            raise ValueError(f"unsupported frame dtype {a.dtype}")
        a = np.clip(np.rint(a), 0, 255).astype(np.uint8)
    if (a.shape[1], a.shape[0]) != FRAME:
        from PIL import Image

        a = np.asarray(Image.fromarray(a).resize(FRAME))
    return a


def _teal(a: np.ndarray) -> np.ndarray:
    """Highlight teal: the bar is about (74,199,165), the Yes/No button about (73,209,197)."""
    r, g, b = (a[..., i].astype(np.int16) for i in range(3))  # signed: uint8 differences would wrap
    return (r <= 115) & (g >= 160) & (b >= 120) & (b <= 225) & ((g - r) >= 85) & ((g - b) >= -10)


def _longest_run(mask_row: np.ndarray):
    """(length, start) of the longest run of True in a 1-D bool array."""
    best, best_s, s = 0, 0, None
    for i, v in enumerate(np.append(mask_row, False)):
        if v and s is None:
            s = i
        elif not v and s is not None:
            if i - s > best:
                best, best_s = i - s, s
            s = None
    return best, best_s


def _row_y(k: int) -> int:
    return SLOT_TOP + SLOT_PITCH * k


def _slot_scan(a: np.ndarray, teal: np.ndarray, slots: int):
    """Per slot: ('hl'|'dark'|'flat'|None, run length, run start) measured on rows near the bar's top and bottom edge (no text there)."""
    out = []
    dark = a.astype(np.int32).sum(axis=2) <= 16
    for k in range(slots):
        best = None
        for off in (1, 21):  # rows near the bar's top and bottom edge: no text there
            y = _row_y(k) + off
            n, s = _longest_run(teal[y])
            if n >= 120:
                cand = ("hl", n, s)
            else:
                n, s = _longest_run(dark[y])
                if n >= 120:
                    cand = ("dark", n, s)
                else:
                    row = a[y, 60:740].astype(np.int32)
                    flat = (row.max(axis=0) - row.min(axis=0)).max() <= 10 and 20 <= row.mean() <= 140
                    cand = ("flat", 680, 60) if flat else (None, 0, 0)
            if best is None or cand[1] > best[1]:
                best = cand
        out.append(best)
    return out


def _title_ink(a: np.ndarray, y0=8, y1=70, x0=200, x1=600) -> np.ndarray:
    """White title pixels in the centred title box (the HUD's LIFE label at the top left is outside it)."""
    return a[y0:y1, x0:x1].min(axis=2) >= 190


def _first_glyph_kind(a: np.ndarray):
    """'S' (SAVE GAME) or 'L' (LOAD GAME) from the first title glyph; None when it cannot be told.

    L has no ink in its top-right quarter, S has its upper arc there. Measured on the real SAVE GAME title; the L
    side is only exercised by SYNTHETIC glyphs (UNVERIFIED on a real LOAD GAME title)."""
    ink = _title_ink(a)
    cols = ink.any(axis=0)
    xs = np.nonzero(cols)[0]
    if xs.size < 30:
        return None
    x0 = int(xs[0])
    x1 = x0
    while x1 + 1 < ink.shape[1] and cols[x1 + 1]:  # first connected run of ink columns = first glyph
        x1 += 1
    rows = np.nonzero(ink[:, x0 : x1 + 1].any(axis=1))[0]
    y0, y1 = int(rows[0]), int(rows[-1])
    h, w = y1 - y0 + 1, x1 - x0 + 1
    if h < 6 or w < 4:
        return None
    g = ink[y0 : y1 + 1, x0 : x1 + 1]
    q_tr = g[: h // 3, w // 2 :].mean()  # top-right third
    q_bl = g[2 * h // 3 :, : w // 2].mean()  # bottom-left third
    if q_tr >= 0.18 and q_bl >= 0.08:
        return "S"
    if q_tr <= 0.06 and g[2 * h // 3 :, :].mean() >= 0.3:
        return "L"
    return None


def _edit_cursor(a: np.ndarray, hl_row: int) -> bool:
    """True when the highlighted list row ends with the '_' edit cursor (ink only in the bottom rows, 5..20 px wide)."""
    y0 = _row_y(hl_row)
    band = a[y0 + 2 : y0 + 21, 56:744].astype(np.int32).sum(axis=2) <= 200  # dark text pixels on the teal bar
    cols = np.nonzero(band.any(axis=0))[0]
    if cols.size == 0:
        return False
    last = cols[-1]
    start = last
    while start - 1 >= 0 and band[:, start - 1].any():
        start -= 1
    width = last - start + 1
    rows = np.nonzero(band[:, start : last + 1].any(axis=1))[0]
    return 5 <= width <= 20 and rows.size > 0 and rows[0] >= 13 and (rows[-1] - rows[0]) <= 3


def _prompt(a: np.ndarray, teal: np.ndarray):
    """Overwrite prompt: a flat grey panel with a teal Yes/No button. Returns ('yes'|'no'|None)."""
    region = a[225:365, 170:630].astype(np.int32)
    spread = region.max(axis=2) - region.min(axis=2)
    flat_grey = (spread <= 4) & (region[..., 0] >= 20) & (region[..., 0] <= 48)
    if flat_grey.mean() < 0.5:
        return None
    btn = teal[290:375, 200:600]
    ys, xs = np.nonzero(btn)
    if xs.size < 150:
        return None
    return "yes" if (xs.mean() + 200) < 400 else "no"


def analyze(frame, expect: str | None = None) -> MenuReading:
    """Classify one frame. `expect` ('save_list' or 'load_list') only breaks a tie when the list title is unreadable."""
    a = as_array(frame)
    teal = _teal(a)

    slots = _slot_scan(a, teal, LIST_SLOTS)
    choice = _prompt(a, teal)
    if choice:
        if slots[0][1] >= 560 and slots[0][0] in ("hl", "dark", "flat"):
            return MenuReading("overwrite_prompt", choice=choice, why="grey panel with a teal button over a list")
        return MenuReading("exit_prompt", choice=choice, why="grey panel with a teal button, no list behind it")

    hl = [k for k, (kind, *_rest) in enumerate(slots) if kind == "hl"]

    if len(hl) == 1:
        k = hl[0]
        _, n, start = slots[k]
        if n >= 560 and start <= 90:  # wide bar: a save/load list
            others = sum(1 for j, (kind, *_r) in enumerate(slots) if j != k and kind in ("dark", "flat"))
            if others >= 3:
                kind = _first_glyph_kind(a)
                if kind == "L":
                    return MenuReading("load_list", row=k, why="wide bar, L title")
                if kind == "S":
                    if k == 0 and _edit_cursor(a, 0):
                        return MenuReading("name_entry", row=0, why="wide bar, S title, edit cursor")
                    return MenuReading("save_list", row=k, why="wide bar, S title")
                if expect in ("save_list", "load_list"):
                    return MenuReading(expect, row=k, why="wide bar, title unreadable, expected state taken")
                return MenuReading("unknown", row=k, why="wide bar, title unreadable")
        elif 340 <= n <= 460:  # narrow bar: a text menu
            blacks = sum(
                1 for j, (kind, nn, ss) in enumerate(slots[:PAUSE_SLOTS]) if j != k and kind == "dark" and nn >= 150
            )
            if blacks >= 4:
                outside = a.astype(np.int32).sum(axis=2)
                outside_mask = np.ones(outside.shape, bool)
                outside_mask[90:340, 150:650] = False
                dark_bg = (outside[outside_mask] < 60).mean() >= 0.97
                if dark_bg:
                    return MenuReading("main_menu", row=k, why="menu bars on a black background (geometry guess)")
                return MenuReading("pause_menu", row=k, why="six narrow bars over the game")

    total = a.astype(np.int32).sum(axis=2)
    if (total < 30).mean() >= 0.985:
        return MenuReading("loading", why="black frame")
    return MenuReading("play", why="no menu structure (by exclusion; cutscenes and codec also land here)")


def read_menu(frame, expect: str | None = None) -> MenuReading:
    """analyze() that never raises: a missing or broken frame reads as unknown (for the live loops)."""
    try:
        return analyze(frame, expect)
    except Exception:  # noqa: BLE001
        return MenuReading("unknown", why="unreadable frame")


def classify_menu(frame, expect: str | None = None) -> str:
    """The state label for one normalised 800x600 frame (see module docstring)."""
    try:
        return analyze(frame, expect).state
    except Exception:  # noqa: BLE001 - a bad frame is "unknown", never an exception in the live loop
        return "unknown"


def menu_row(frame, expect: str | None = None) -> int | None:
    """Highlighted row of a pause menu or list (0 = top), None when the frame is neither."""
    try:
        r = analyze(frame, expect)
    except Exception:  # noqa: BLE001
        return None
    return r.row if r.state in ("pause_menu", "save_list", "load_list", "name_entry", "main_menu") else None


def prompt_choice(frame) -> str | None:
    """'yes' or 'no' for the highlighted button of the overwrite prompt, None when it is not showing."""
    try:
        return analyze(frame).choice
    except Exception:  # noqa: BLE001
        return None


def validate_expect(expect) -> None:
    """Raise ValueError when `expect` is not in the matches() grammar (checked once when a plan is built or run)."""
    if not isinstance(expect, str) or not expect:
        raise ValueError("expect must be a non-empty string")
    for alt in expect.split("|"):
        alt, hash_, choice = alt.partition("#")
        state, at, row = alt.partition("@")
        if state not in STATES:
            raise ValueError(f"unknown state {state!r} in {expect!r}")
        if at and not row.isdigit():
            raise ValueError(f"bad row {row!r} in {expect!r}")
        if hash_ and choice not in ("yes", "no"):
            raise ValueError(f"bad prompt choice {choice!r} in {expect!r}")


def matches(expect: str, reading: MenuReading) -> bool:
    """Does a reading satisfy an expectation string?

    Grammar: 'a|b' any of; 'state@row' also needs the highlighted row (rows past the last visible slot count as the
    last slot, because a long list scrolls under a fixed bottom cursor: UNVERIFIED); 'state#yes' / 'state#no' also needs
    that prompt button highlighted; save_list and name_entry are one screen. Never raises: a malformed expectation or a
    reading that is not a MenuReading (for example None) matches nothing (see validate_expect for a strict check)."""
    if not isinstance(reading, MenuReading):
        return False
    try:
        validate_expect(expect)
    except ValueError:
        return False
    for alt in str(expect).split("|"):
        alt, _, want_choice = alt.partition("#")
        state, _, row = alt.partition("@")
        ok_states = EQUIVALENT.get(state, {state})
        if reading.state not in ok_states:
            continue
        if want_choice and reading.choice != want_choice:
            continue
        if row:
            want = int(row)
            cap = LIST_SLOTS - 1 if reading.state in ("save_list", "load_list", "name_entry") else PAUSE_SLOTS - 1
            if reading.row is None or reading.row != min(want, cap):
                continue
        return True
    return False
