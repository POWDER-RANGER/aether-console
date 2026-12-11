"""SYNTHETIC tests for menu_state: every frame here is drawn with PIL/numpy from the measured geometry and colours of
the game's menus (no real capture is stored in the repo). They show the classifier's logic holds on drawn frames; they
say nothing about the live game beyond the calibration notes in engineering/SAVE-OPS.md."""

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live")]

import menu_state as ms  # noqa: E402

TEAL = (74, 199, 165)
BTN = (73, 209, 197)
PANEL = (31, 31, 31)
GREY = (88, 89, 88)


def game_bg(seed=1, dark=False):
    rng = np.random.default_rng(seed)
    base = rng.integers(10, 100, size=(600, 800, 1))
    a = np.concatenate([base * 0.5, base * 0.9, base * 0.8], axis=2)
    if dark:
        a = a * 0.3
    return Image.fromarray(a.astype(np.uint8))


def _hud(d):
    d.rectangle([50, 50, 101, 61], fill=(235, 235, 235))  # the HUD's LIFE label sits top left


def _glyphs(d, kind, y=25, h=18):
    """Title SYNTHETIC glyphs: S or L first, then three more letters after a gap, centred around x=400."""
    x = 330
    if kind == "none":  # a title that cannot be read at all
        return
    if kind == "S":
        d.rectangle([x, y, x + 11, y + 3], fill=(255, 255, 255))  # top bar
        d.rectangle([x, y, x + 3, y + h // 2], fill=(255, 255, 255))  # upper left
        d.rectangle([x, y + h // 2 - 2, x + 11, y + h // 2 + 1], fill=(255, 255, 255))  # middle bar
        d.rectangle([x + 8, y + h // 2, x + 11, y + h], fill=(255, 255, 255))  # lower right
        d.rectangle([x, y + h - 3, x + 11, y + h], fill=(255, 255, 255))  # bottom bar
    elif kind == "L":
        d.rectangle([x, y, x + 3, y + h], fill=(255, 255, 255))
        d.rectangle([x, y + h - 3, x + 11, y + h], fill=(255, 255, 255))
    for i in range(3):
        d.rectangle([x + 20 + i * 18, y, x + 20 + i * 18 + 3, y + h], fill=(255, 255, 255))
        d.rectangle([x + 20 + i * 18, y, x + 31 + i * 18, y + 3], fill=(255, 255, 255))


def pause_bars(d, row, x0=203, x1=599):
    for k in range(ms.PAUSE_SLOTS):
        y = 101 + 40 * k
        d.rectangle([x0, y - 1, x1, y + 23], outline=(185, 185, 185))
        d.rectangle([x0 + 1, y, x1 - 1, y + 22], fill=TEAL if k == row else (0, 0, 0))
        d.rectangle([x0 + 150, y + 6, x0 + 240, y + 16], fill=(20, 20, 20) if k == row else (200, 200, 200))  # text


def list_bars(d, row, saves, edit_cursor=False):
    for k in range(ms.LIST_SLOTS):
        y = 101 + 40 * k
        d.rectangle([56, y - 1, 744, y + 23], outline=(185, 185, 185))
        fill = TEAL if k == row else ((0, 0, 0) if k < saves else GREY)
        d.rectangle([57, y, 743, y + 22], fill=fill)
        if k == row or k < saves:
            d.rectangle([62, y + 6, 100, y + 16], fill=(10, 10, 10) if k == row else (200, 200, 200))
    if edit_cursor:
        y = 101 + 40 * row
        d.rectangle([102, y + 17, 110, y + 19], fill=(10, 10, 10))
    d.polygon([(400, 85), (394, 93), (406, 93)], fill=(200, 200, 200))  # scroll arrow


def render(state, row=0, saves=4, choice="yes", title=None, bg_seed=1, edit_cursor=False, dark_bg=False):
    """SYNTHETIC frame for a state. title: 'S', 'L' or None (unreadable)."""
    if state == "loading":
        return Image.new("RGB", ms.FRAME, (0, 0, 0))
    list_like = state in ("save_list", "load_list", "name_entry", "overwrite_prompt")
    bg = Image.new("RGB", ms.FRAME, (0, 0, 0)) if (state == "main_menu" or dark_bg) else game_bg(bg_seed)
    d = ImageDraw.Draw(bg)
    if state == "play":
        _hud(d)
        return bg
    if state in ("pause_menu", "main_menu"):
        _hud(d)
        d.rectangle([330, 20, 470, 40], fill=(240, 240, 240))
        pause_bars(d, row)
    elif list_like:
        _glyphs(d, title if title is not None else ("L" if state == "load_list" else "S"))
        list_bars(d, row, saves, edit_cursor or state == "name_entry")
    if state in ("overwrite_prompt", "exit_prompt"):
        if state == "exit_prompt":
            _hud(d)
        else:
            _glyphs(d, "S")
            list_bars(d, 0, saves, True)
        d.rectangle([126, 216, 674, 380], fill=PANEL, outline=(200, 200, 200))
        d.rectangle([180, 255, 600, 270], fill=(210, 210, 210))  # the sentence
        d.rectangle([286, 314, 386, 358], fill=BTN if choice == "yes" else (0, 0, 0), outline=(200, 200, 200))
        d.rectangle([410, 314, 510, 358], fill=BTN if choice == "no" else (0, 0, 0), outline=(200, 200, 200))
    return bg


def test_pause_menu_rows_are_read():
    for row in range(ms.PAUSE_SLOTS):
        r = ms.analyze(render("pause_menu", row=row))
        assert (r.state, r.row) == ("pause_menu", row)


def test_pause_menu_over_dark_scene_still_pause_menu():
    assert ms.classify_menu(render("pause_menu", row=2, dark_bg=False, bg_seed=7)) == "pause_menu"


def test_list_rows_and_titles():
    for row in range(ms.LIST_SLOTS):
        r = ms.analyze(render("save_list", row=row if row else 1))
        assert r.state == "save_list" and r.row == (row if row else 1)
        r = ms.analyze(render("load_list", row=row))
        assert (r.state, r.row) == ("load_list", row)


def test_name_entry_is_the_save_list_with_an_edit_cursor():
    assert ms.classify_menu(render("name_entry", row=0)) == "name_entry"
    assert ms.classify_menu(render("save_list", row=0)) == "save_list"
    # the two read as one screen for plan steps
    assert ms.matches("save_list@0", ms.analyze(render("name_entry", row=0)))
    assert ms.matches("name_entry", ms.analyze(render("save_list", row=0)))


def test_overwrite_prompt_reports_the_highlighted_button():
    assert ms.analyze(render("overwrite_prompt", choice="yes")).choice == "yes"
    r = ms.analyze(render("overwrite_prompt", choice="no"))
    assert r.state == "overwrite_prompt" and r.choice == "no"
    assert ms.prompt_choice(render("overwrite_prompt", choice="no")) == "no"
    assert ms.prompt_choice(render("pause_menu")) is None


def test_exit_prompt_is_not_an_overwrite_prompt():
    r = ms.analyze(render("exit_prompt", choice="yes"))
    assert r.state == "exit_prompt" and r.choice == "yes"
    assert ms.matches("exit_prompt#yes", r) and not ms.matches("exit_prompt#no", r)
    assert ms.analyze(render("exit_prompt", choice="no")).choice == "no"


def test_loading_play_and_dark_play():
    assert ms.classify_menu(render("loading")) == "loading"
    assert ms.classify_menu(render("play")) == "play"
    assert ms.classify_menu(game_bg(3, dark=True)) == "play"  # a dim scene is not a loading screen


def test_main_menu_geometry_on_black_is_not_a_pause_menu():
    # UNVERIFIED label: the main menu has never been captured; this only tests the black-background rule.
    assert ms.classify_menu(render("main_menu", row=0)) == "main_menu"


def test_hud_teal_and_single_wide_bar_are_not_menus():
    im = render("play")
    d = ImageDraw.Draw(im)
    d.rectangle([60, 520, 330, 560], fill=TEAL)  # a teal HUD panel
    d.rectangle([56, 300, 744, 323], fill=TEAL)  # one wide teal bar and nothing around it
    assert ms.classify_menu(im) == "play"


def test_unreadable_title_needs_an_expectation():
    im = render("save_list", row=1, title="none")
    assert ms.classify_menu(im) == "unknown"
    assert ms.classify_menu(im, expect="load_list") == "load_list"
    assert ms.analyze(im, expect="save_list").state == "save_list"


def test_frame_of_another_size_is_resized():
    big = render("pause_menu", row=3).resize((1600, 1200))
    assert ms.classify_menu(big) == "pause_menu"
    arr = np.asarray(render("save_list", row=2))
    assert ms.classify_menu(arr) == "save_list"


def test_garbage_never_raises():
    assert ms.classify_menu(None) == "unknown"
    assert ms.classify_menu(np.zeros((3, 3))) == "unknown"
    assert ms.read_menu(object()).state == "unknown"
    assert ms.menu_row(None) is None


def test_menu_row_helper():
    assert ms.menu_row(render("pause_menu", row=4)) == 4
    assert ms.menu_row(render("play")) is None


def test_matches_grammar():
    r = ms.analyze(render("pause_menu", row=2))
    assert ms.matches("pause_menu", r) and ms.matches("pause_menu@2", r)
    assert not ms.matches("pause_menu@1", r) and not ms.matches("play", r)
    assert ms.matches("play|pause_menu@2", r)
    deep = ms.analyze(render("load_list", row=9))
    assert ms.matches("load_list@14", deep)  # rows past the last slot sit on the last slot (assumption, UNVERIFIED)
    assert not ms.matches("load_list@3", deep)


def test_states_are_the_documented_vocabulary():
    for s in (
        "play",
        "pause_menu",
        "save_list",
        "load_list",
        "main_menu",
        "name_entry",
        "overwrite_prompt",
        "loading",
        "unknown",
    ):
        assert s in ms.STATES
    assert len(ms.PAUSE_ROWS) == ms.PAUSE_SLOTS == 6


def test_synthetic_bluish_cyan_is_not_teal_and_not_a_menu():
    """SYNTHETIC regression: _teal used uint8 arithmetic, so (g - b) >= -10 wrapped and was always true."""
    a = np.zeros((600, 800, 3), np.uint8)
    a[...] = (60, 170, 225)  # bright blue-cyan: green well below blue, must not count as the highlight teal
    assert not ms._teal(a).any()
    assert ms.classify_menu(Image.fromarray(a)) == "play"
    # the real highlight colours still pass
    t = np.zeros((1, 1, 3), np.uint8)
    t[...] = TEAL
    assert ms._teal(t).all()
    t[...] = BTN
    assert ms._teal(t).all()
    # a blue-cyan bar of menu size is not a highlight either
    img = render("pause_menu", row=2)
    b = np.asarray(img).copy()
    b[_bar_y(2) : _bar_y(2) + 23, 203:599] = (60, 170, 225)
    assert ms.classify_menu(Image.fromarray(b)) != "pause_menu"


def _bar_y(k):
    return ms.SLOT_TOP + ms.SLOT_PITCH * k


def test_synthetic_float_and_other_dtype_frames_are_converted_not_misread():
    img = np.asarray(render("pause_menu", row=2))
    f01 = img.astype(np.float32) / 255.0
    assert ms.classify_menu(f01) == "pause_menu" and ms.menu_row(f01) == 2
    f255 = img.astype(np.float64)
    assert ms.classify_menu(f255) == "pause_menu"
    i32 = img.astype(np.int32)
    assert ms.classify_menu(i32) == "pause_menu"
    assert ms.as_array(f01).dtype == np.uint8
    with pytest.raises(ValueError):
        ms.as_array(np.full((600, 800, 3), np.nan, np.float32))
    with pytest.raises(ValueError):
        ms.as_array(np.zeros((600, 800, 3), bool))
    assert ms.classify_menu(np.zeros((600, 800, 3), bool)) == "unknown"


def test_synthetic_matches_never_raises_and_validate_expect_is_strict():
    r = ms.MenuReading("pause_menu", row=2)
    assert ms.matches("pause_menu@x", r) is False
    assert ms.matches("pause_menu@2", None) is False
    assert ms.matches("nonsense", r) is False
    assert ms.matches("overwrite_prompt#maybe", ms.MenuReading("overwrite_prompt", choice="yes")) is False
    assert ms.matches("pause_menu@2", r) is True
    for good in ("play", "pause_menu@2", "save_list@0|load_list@3", "overwrite_prompt#yes"):
        ms.validate_expect(good)
    for bad in ("", "pause_menu@x", "pause_menu@", "bogus", "exit_prompt#maybe", None, 5):
        with pytest.raises(ValueError):
            ms.validate_expect(bad)
