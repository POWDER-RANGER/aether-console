"""SYNTHETIC tests for save_ops: plans, name rules, row ordering by modification time (temp files), and a fake game
(a small state machine that draws synthetic menu frames) that the plans are executed against with injected press / grab /
sleep / now. They show the safety logic holds (no overwrite of the owner's saves, back out on a mismatch, never confirm
an unexpected prompt). They say nothing about the live game: the live driver save_ops_live.py has never been run."""

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-eval" / "live"), str(Path(__file__).resolve().parent)]

import menu_state as ms  # noqa: E402
import save_ops as so  # noqa: E402
import save_ops_live as sol  # noqa: E402
from test_menu_state import render  # noqa: E402

OWNER = ["Cell b", "Cell A", "Tank hangar C", "Armory A"]


# ---- plans ---------------------------------------------------------------------------------------------------------


def test_plan_save_path_matches_what_was_seen_live():
    steps = so.plan_save("bot dock 1", OWNER)
    assert steps[0] == so.Step("BACK", "pause_menu@0", 2.5)
    assert [s.button for s in steps[1:4]] == ["DPAD_DOWN", "DPAD_DOWN", "START"]
    assert steps[3].expect == "save_list@0"
    typed = "".join(s.button[4:] for s in steps if s.button.startswith("KEY:"))
    assert typed == "bot dock 1"
    assert sum(s.button == "NORTH" for s in steps) == so.CLEAR_PRESSES
    assert steps[-2].button == "START" and steps[-2].expect == "pause_menu@2"
    assert steps[-1].button == "BACK"
    # a Step is a plain (button, expect, timeout_s) triple
    b, e, t = steps[0]
    assert (b, e, t) == ("BACK", "pause_menu@0", 2.5)


def test_plan_save_from_the_open_pause_menu_skips_the_open_step():
    steps = so.plan_save("bot a", [], start="pause_menu")
    assert steps[0].button == "DPAD_DOWN"


def test_existing_name_is_refused_case_insensitively():
    with pytest.raises(so.SaveOpsError, match="already exists"):
        so.plan_save("bot dock 1", ["BOT DOCK 1"])
    assert so.plan_save("bot dock 1", ["BOT DOCK 1"], allow_overwrite=True)


def test_allow_overwrite_plan_has_the_prompt_steps_only_when_the_name_exists():
    over = so.plan_save("bot dock 1", ["bot dock 1"], allow_overwrite=True)
    assert [s.expect for s in over[-3:]] == ["overwrite_prompt#yes", "pause_menu@2", "play"]
    plain = so.plan_save("bot dock 1", [], allow_overwrite=True)
    assert not any("overwrite" in s.expect for s in plain)


@pytest.mark.parametrize("name", ["cell a", "Cell A", "tank hangar c", "armory a", "cell b"])
def test_owner_saves_are_never_overwritten_even_with_allow_overwrite(name):
    with pytest.raises(so.SaveOpsError):
        so.plan_save(name.lower(), [name], allow_overwrite=True)
    with pytest.raises(so.SaveOpsError):
        so.plan_save(name.lower(), [], allow_overwrite=True)


@pytest.mark.parametrize(
    "name",
    ["", " bot", "bot ", "bot  x", "Bot x", "bot_x", "bot-x", "x" * 25, "abcdefghij klmn", "bot\tx"],
)
def test_untypeable_names_are_refused(name):
    with pytest.raises(so.SaveOpsError):
        so.plan_save(name, [])


def test_default_names_use_the_bot_prefix_and_skip_taken_ones():
    assert so.default_save_name([]) == "bot dock 1"
    assert so.default_save_name(["Bot Dock 1", "bot dock 2"]) == "bot dock 3"
    assert so.default_save_name(OWNER, "Cell A!").startswith("bot cell a ")


def test_plan_load_walks_the_list_and_bounds_rows():
    steps = so.plan_load(3)
    assert [s.button for s in steps] == ["BACK", "DPAD_DOWN", "START", "DPAD_DOWN", "DPAD_DOWN", "DPAD_DOWN", "START"]
    assert steps[1].expect == "pause_menu@1" and steps[2].expect == "load_list@0"
    assert [s.expect for s in steps[3:6]] == ["load_list@1", "load_list@2", "load_list@3"]
    assert so.plan_load(0)[-1].button == "START"
    assert so.plan_load(so.MAX_LOAD_ROW)  # row 9 is the last visible slot
    for bad in (-1, so.MAX_LOAD_ROW + 1, 12, so.MAX_ROWS + 1):  # rows past the last slot are refused (scrolling unseen)
        with pytest.raises(so.SaveOpsError):
            so.plan_load(bad)


def test_plan_new_game_launch_is_a_repeat_tap_and_menu_path_never_confirms_yes():
    assert so.plan_new_game("launch") == [so.Step("REPEAT:EAST", "play", 240.0)]
    steps = so.plan_new_game("play")
    i = [s.button for s in steps].index("DPAD_RIGHT")
    assert steps[i].expect == "exit_prompt#no"  # the highlight must be on No before the START that follows
    assert steps[i + 1].button == "START"
    assert steps[-1].button == "REPEAT:EAST"
    with pytest.raises(so.SaveOpsError):
        so.plan_new_game("nowhere")


def test_assign_keys_maps_typed_characters_onto_spare_buttons():
    steps = so.plan_save("bot dock 1", [])
    mapping, out = so.assign_keys(steps)
    assert not any(s.button.startswith("KEY:") for s in out)
    assert len(mapping) == len(set("bot dock 1")) == 8
    assert set(mapping) <= set(so.SPARE_BUTTONS)
    assert mapping[out[4 + so.CLEAR_PRESSES].button] == ord("B")  # first typed char 'b'
    assert 0x20 in mapping.values() and ord("1") in mapping.values()
    # the buttons the menu needs are never taken
    for needed in ("START", "BACK", "NORTH", "DPAD_UP", "DPAD_DOWN", "DPAD_RIGHT"):
        assert needed not in mapping


# ---- the saved games folder ------------------------------------------------------------------------------------


def _make_saves(tmp_path, spec):
    """spec: [(name, mtime)] -> files of 8192 bytes."""
    for name, t in spec:
        p = tmp_path / name
        p.write_bytes(b"\0" * so.SAVE_FILE_BYTES)
        os.utime(p, (t, t))
    return tmp_path


def test_row_for_is_newest_first_by_modification_time(tmp_path):
    d = _make_saves(tmp_path, [("Armory A", 100), ("Tank hangar C", 300), ("Cell A", 500), ("Cell b", 700)])
    assert [so.row_for(n, d) for n in ("Cell b", "Cell A", "Tank hangar C", "Armory A")] == [0, 1, 2, 3]
    assert so.row_for("cell B", d) == 0  # case-insensitive like the file system


def test_a_new_save_pushes_the_older_ones_down_one_row(tmp_path):
    d = _make_saves(tmp_path, [("Armory A", 100), ("Cell A", 500)])
    assert so.row_for("Armory A", d) == 1
    _make_saves(tmp_path, [("bot dock 1", 900)])
    assert so.row_for("Armory A", d) == 2 and so.row_for("bot dock 1", d) == 0


def test_row_for_missing_save_raises(tmp_path):
    with pytest.raises(so.SaveNotFound):
        so.row_for("nope", _make_saves(tmp_path, [("a", 1)]))


def test_row_for_works_past_ten_saves(tmp_path):
    d = _make_saves(tmp_path, [(f"s{i:02d}", 1000 + i) for i in range(14)])
    assert so.row_for("s00", d) == 13 and so.row_for("s13", d) == 0


def test_stray_files_do_not_shift_the_row_index(tmp_path):
    d = _make_saves(tmp_path, [("a", 100), ("b", 200), ("desktop.ini", 900), ("Thumbs.db", 950), (".hidden", 990)])
    assert [n for n, _m, _s in so.list_saves(d)] == ["b", "a"]
    assert so.row_for("a", d) == 1


def test_load_save_refuses_a_row_past_the_last_slot_before_touching_the_game(tmp_path):
    d = _make_saves(tmp_path, [(f"s{i:02d}", 1000 + i) for i in range(14)])
    res = sol.load_save(0, "s00", savedir=d)  # row 13; no Session is opened, so handle 0 is never used
    assert not res.ok and res.row == 13 and "scrolling" in res.why


def test_protected_changes_include_deleted_renamed_and_new_files():
    before = {"cell a": (1.0, 8192), "cell b": (2.0, 8192)}
    assert sol._protected_changes(before, dict(before)) == []
    assert sol._protected_changes(before, {"cell a": (1.0, 8192)}) == ["cell b"]  # deleted or renamed away
    assert sol._protected_changes(before, {**before, "cell a": (5.0, 8192)}) == ["cell a"]  # touched
    assert sol._protected_changes(before, {**before, "armory a": (3.0, 8192)}) == ["armory a"]  # appeared


def test_snapshot_only_holds_protected_files(tmp_path):
    d = _make_saves(tmp_path, [("Cell A", 100), ("bot dock 1", 200)])
    assert list(sol._snapshot(d)) == ["cell a"]


def test_verify_file_reports_a_good_save_and_a_missing_or_short_one(tmp_path, monkeypatch):
    monkeypatch.setattr(sol, "SAVE_VERIFY_S", 0.2)
    import time as _t

    now = _t.time()
    d = _make_saves(tmp_path, [("bot a", now)])
    ok = sol._verify_file(d, "bot a", now, None, "; note")
    assert ok.ok and ok.why == "saved; note" and ok.file == "bot a"
    miss = sol._verify_file(d, "bot b", now, None)
    assert not miss.ok and "no file named" in miss.why
    (d / "bot c").write_bytes(b"\0" * 10)
    short = sol._verify_file(d, "bot c", now - 5, None)
    assert not short.ok and "bytes" in short.why


def test_cli_needs_a_name_and_a_known_command(capsys):
    for argv in (["x", "plan-save"], ["x", "save", "--go"], ["x", "load"], ["x", "classify"], ["x", "nonsense"]):
        assert sol.main(argv) == 2
    assert "usage" in capsys.readouterr().out


# ---- a fake game -------------------------------------------------------------------------------------------------


class FakeGame:
    """SYNTHETIC menu state machine drawing synthetic frames. Mirrors only what was seen live, plus a guessed load list."""

    def __init__(self, saves, mapping=None, default="Cell A", loads_to="play", back_closes_pause=True):
        self.saves = list(saves)
        self.chars = {b: chr(vk).lower() if vk != 0x20 else " " for b, vk in (mapping or {}).items()}
        self.state, self.row, self.text = "play", 0, default
        self.default = default
        self.t = 0.0
        self.pressed = []
        self.written = []
        self.overwritten = []
        self.loaded = None
        self.loading_left = 0
        self.loads_to = loads_to
        self.back_closes_pause = back_closes_pause
        self.choice = "yes"

    # injected clock
    def now(self):
        return self.t

    def sleep(self, s):
        self.t += s
        if self.loading_left > 0:
            self.loading_left = max(0, self.loading_left - 1)
            if self.loading_left == 0 and self.state == "loading":
                self.state = self.loads_to

    def press(self, button, hold_s=0.08):
        self.pressed.append((self.state, button))
        st = self.state
        if st == "play":
            if button == "BACK":
                self.state, self.row = "pause_menu", 0
        elif st == "pause_menu":
            if button == "DPAD_DOWN":
                self.row = min(5, self.row + 1)
            elif button == "DPAD_UP":
                self.row = max(0, self.row - 1)
            elif button == "BACK" and self.back_closes_pause:
                self.state = "play"
            elif button == "START":
                if self.row == 0:
                    self.state = "play"
                elif self.row == 1:
                    self.state, self.row, self.cursor = "load_list", 0, 0
                elif self.row == 2:
                    self.state, self.row, self.text = "save_list", 0, self.default
                elif self.row == 5:
                    self.state, self.choice = "exit_prompt", "yes"
        elif st == "save_list":
            if button == "NORTH":
                self.text = self.text[:-1]
            elif button in self.chars:
                self.text += self.chars[button]
            elif button == "BACK":
                self.state, self.row = "pause_menu", 2
            elif button == "START":
                if any(n.casefold() == self.text.casefold() for n in self.saves):
                    self.state, self.choice = "overwrite_prompt", "yes"
                else:
                    self.saves.insert(0, self.text)
                    self.written.append(self.text)
                    self.state, self.row = "pause_menu", 2
        elif st == "overwrite_prompt":
            if button == "DPAD_RIGHT":
                self.choice = "no"
            elif button == "DPAD_LEFT":
                self.choice = "yes"
            elif button == "BACK":
                self.state = "save_list"
            elif button == "START":
                if self.choice == "yes":
                    self.overwritten.append(self.text)
                    self.state, self.row = "pause_menu", 2
                else:
                    self.state = "save_list"
        elif st == "exit_prompt":
            if button == "DPAD_RIGHT":
                self.choice = "no"
            elif button == "BACK":
                self.state = "pause_menu"
            elif button == "START":
                self.state = "main_menu" if self.choice == "no" else "save_list"
        elif st == "load_list":
            if button == "DPAD_DOWN":
                self.cursor = min(len(self.saves) - 1, self.cursor + 1)
            elif button == "DPAD_UP":
                self.cursor = max(0, self.cursor - 1)
            elif button == "BACK":
                self.state, self.row = "pause_menu", 1
            elif button == "START":
                self.loaded = self.saves[self.cursor]
                self.state, self.loading_left = "loading", 3
        return True

    def grab(self):
        s = self.state
        if s == "save_list":
            return render("name_entry", row=0, saves=min(10, len(self.saves) + 1))
        if s == "load_list":
            return render("load_list", row=min(9, self.cursor), saves=min(10, len(self.saves)))
        if s == "overwrite_prompt":
            return render("overwrite_prompt", choice=self.choice, saves=4)
        if s == "exit_prompt":
            return render("exit_prompt", choice=self.choice)
        if s == "pause_menu":
            return render("pause_menu", row=self.row)
        return render(s if s in ("play", "loading", "main_menu") else "play")

    def run(self, steps, **kw):
        return so.run_plan(steps, self.press, self.grab, self.sleep, self.now, classify=ms.read_menu, **kw)


def _save_run(name, saves, fake_saves=None, **kw):
    plan = so.plan_save(name, saves, **kw)
    mapping, steps = so.assign_keys(plan)
    g = FakeGame(fake_saves if fake_saves is not None else saves, mapping)
    return g, g.run(steps)


def test_save_flow_runs_to_the_end_and_types_the_name():
    g, res = _save_run("bot dock 1", OWNER)
    assert res.ok, res.why
    assert g.written == ["bot dock 1"] and g.overwritten == []
    assert g.state == "play" and res.done == res.total


def test_save_flow_with_a_race_on_the_name_never_confirms_the_overwrite():
    # the plan was made when the name was free; by the time START is pressed a file of that name exists
    g, res = _save_run("bot dock 1", OWNER, fake_saves=OWNER + ["bot dock 1"])
    assert not res.ok
    assert "overwrite_prompt" in res.why
    assert g.overwritten == []
    assert not any(b == "START" and s == "overwrite_prompt" for s, b in g.pressed)
    assert g.state == "play" and res.backed_out  # backed out with BACK, not confirmed


def test_allow_overwrite_plan_runs_to_the_end_and_confirms_yes_only_on_the_prompt():
    """SYNTHETIC: the prompt flow is guessed (default highlight Yes); this shows the plan is internally consistent."""
    g, res = _save_run("bot dock 1", ["bot dock 1"], allow_overwrite=True)
    assert res.ok, res.why
    assert g.overwritten == ["bot dock 1"] and g.written == []
    assert g.state == "play"


def test_a_lagging_highlight_on_an_expected_prompt_is_waited_for_not_treated_as_unexpected():
    """SYNTHETIC: the exit prompt highlight moves 0.4 s after the key; the step expects exit_prompt#no."""

    class Lagging(FakeGame):
        def press(self, button, hold_s=0.08):
            ok = super().press(button, hold_s)
            self.t_press = self.t
            self.prev_choice = "yes" if button == "DPAD_RIGHT" else self.choice
            return ok

        def grab(self):
            if self.state == "exit_prompt" and getattr(self, "t_press", None) is not None:
                if self.t - self.t_press < 0.4:
                    return render("exit_prompt", choice=self.prev_choice)
            return super().grab()

    g = Lagging(OWNER)
    res = g.run(so.plan_new_game("play"), until=lambda st, r: True)
    assert res.ok, res.why
    assert g.choice == "no" and g.state == "main_menu"


def test_an_expected_prompt_with_the_wrong_highlight_times_out_and_never_confirms():
    """SYNTHETIC: the overwrite plan needs Yes; if the prompt keeps showing No it must back out, not press START."""

    class NoDefault(FakeGame):
        def press(self, button, hold_s=0.08):
            ok = super().press(button, hold_s)
            if self.state == "overwrite_prompt":
                self.choice = "no"
            return ok

    plan = so.plan_save("bot dock 1", ["bot dock 1"], allow_overwrite=True)
    mapping, steps = so.assign_keys(plan)
    g = NoDefault(["bot dock 1"], mapping)
    res = g.run(steps)
    assert not res.ok and "overwrite_prompt#yes" in res.why
    assert g.overwritten == []
    assert not any(b == "START" and s == "overwrite_prompt" for s, b in g.pressed)


def test_a_none_frame_and_the_default_classifier_do_not_raise_and_abort_is_read_once():
    calls = {"n": 0}

    def abort():
        calls["n"] += 1
        return "stop_file"

    res = so.run_plan(
        so.plan_save("bot a", []), lambda b, h: True, lambda: None, lambda s: None, lambda: 0.0, abort=abort
    )
    assert not res.ok and res.why == "aborted before step 0: stop_file"
    assert calls["n"] == 1
    res = so.run_plan(
        [so.Step("BACK", "pause_menu@0", 0.5)],
        lambda b, h: True,
        lambda: None,
        lambda s: None,
        iter(range(0, 50)).__next__,
    )
    assert not res.ok and "unknown" in res.why  # no exception from a None frame


def test_save_flow_stops_when_the_pause_menu_does_not_open():
    plan = so.plan_save("bot a", [])
    mapping, steps = so.assign_keys(plan)
    g = FakeGame([], mapping)
    g.state = "loading"  # a screen on which BACK does nothing
    res = g.run(steps)
    assert not res.ok and res.done == 0 and "wanted 'pause_menu@0'" in res.why
    assert all(b in ("BACK",) for _s, b in g.pressed)  # nothing but the first key and the back-out presses


def test_save_flow_flags_a_pause_menu_that_never_closes_but_the_save_is_kept():
    plan = so.plan_save("bot dock 1", OWNER)
    mapping, steps = so.assign_keys(plan)
    g = FakeGame(OWNER, mapping, back_closes_pause=False)
    res = g.run(steps)
    assert g.written == ["bot dock 1"]  # the save itself happened
    assert not res.ok and res.done == res.total - 1 and "'play'" in res.why


def test_abort_callback_stops_before_the_next_key():
    plan = so.plan_save("bot a", [])
    mapping, steps = so.assign_keys(plan)
    g = FakeGame([], mapping)
    calls = {"n": 0}

    def abort():
        calls["n"] += 1
        return "stop_file" if calls["n"] > 6 else False

    res = g.run(steps, abort=abort)
    assert not res.ok and "stop_file" in res.why
    assert len(g.pressed) < len(steps)


def test_refused_key_ends_the_run():
    g = FakeGame([])
    res = so.run_plan(
        so.plan_save("bot a", []), lambda b, h: False, g.grab, g.sleep, g.now, classify=ms.read_menu, back_out=False
    )
    assert not res.ok and "refused" in res.why


def test_load_flow_picks_the_right_row_on_a_short_and_a_long_list():
    names = [f"s{i:02d}" for i in range(14)]  # newest first
    for row in (0, 1, 5, 9):
        g = FakeGame(names)
        res = g.run(so.plan_load(row))
        assert res.ok, res.why
        assert g.loaded == names[row]
        assert g.state in ("loading", "play")  # the last step accepts either; the live driver then waits for play


def test_load_flow_stops_on_an_unexpected_prompt():
    class Confirming(FakeGame):
        def press(self, button, hold_s=0.08):
            ok = super().press(button, hold_s)
            if self.state == "loading":  # a guessed "are you sure" panel instead of loading
                self.state, self.choice = "exit_prompt", "yes"
            return ok

    g = Confirming(["a", "b"])
    res = g.run(so.plan_load(1))
    assert not res.ok and "exit_prompt" in res.why
    assert not any(s == "exit_prompt" and b == "START" for s, b in g.pressed)


def test_new_game_menu_path_selects_no_before_confirming_and_waits_on_until():
    g = FakeGame(OWNER)
    taps = {"n": 0}

    def until(step, reading):
        taps["n"] += 1
        return taps["n"] >= 5

    res = g.run(so.plan_new_game("play"), until=until)
    assert res.ok, res.why
    assert g.state == "main_menu"
    i = [b for _s, b in g.pressed].index("DPAD_RIGHT")
    assert [b for _s, b in g.pressed][i + 1] == "START"  # No was highlighted before the START
    assert g.choice == "no"
    assert [b for _s, b in g.pressed].count("EAST") >= 5


def test_trace_records_every_reading():
    g, res = _save_run("bot a", [])
    assert res.trace and all(len(t) == 5 for t in res.trace)


# ---- review fixes (all SYNTHETIC) ----------------------------------------------------------------------------------


def test_default_name_skips_names_that_cannot_be_typed_instead_of_raising():
    """SYNTHETIC: 'bot dock 123' has 10 distinct characters; with 1..122 taken the next typeable number is used."""
    taken = [f"bot dock {i}" for i in range(1, 123)]
    n = so.default_save_name(taken)
    assert n == "bot dock 124" or len(set(n)) <= so.MAX_DISTINCT_CHARS
    assert n not in taken
    so.check_name(n)


def test_run_plan_refuses_a_repeat_step_without_until_and_presses_nothing():
    g = FakeGame(OWNER)
    res = g.run(so.plan_new_game("launch"))
    assert not res.ok and "until" in res.why and g.pressed == []


def test_run_plan_rejects_a_malformed_expectation_before_the_first_key():
    g = FakeGame(OWNER)
    res = g.run([so.Step("BACK", "pause_menu@0", 2.5), so.Step("DPAD_DOWN", "pause_menu@x", 1.5)])
    assert not res.ok and "bad expectation" in res.why and g.pressed == []


def test_run_plan_survives_a_classifier_that_returns_none_or_raises():
    g = FakeGame(OWNER)
    for bad in (lambda f, h=None: None, lambda f, h=None: 1 / 0):
        res = so.run_plan(
            [so.Step("BACK", "pause_menu@0", 1.0)], g.press, g.grab, g.sleep, g.now, classify=bad, back_out=False
        )
        assert not res.ok and res.state == "unknown"


# ---- the live core paths against a fake Session ----------------------------------------------------------------------


def _fake_session(game, savedir, monkeypatch, *, start_state="play", start_row=0, raises=None, tamper=None):
    """SYNTHETIC: replace save_ops_live.Session so no key is ever sent; the FakeGame draws the frames."""
    game.state, game.row = start_state, start_row
    made = {}

    class FakeSession:
        def __init__(self, h, extra_vks=None, **kw):
            made["mapping"] = dict(extra_vks or {})
            game.chars = {b: chr(vk).lower() if vk != 0x20 else " " for b, vk in made["mapping"].items()}

        def __enter__(self):
            if raises:
                raise raises
            return self

        def __exit__(self, *exc):
            return False

        def grab(self):
            return game.grab()

        def abort(self):
            return False

        def keep_frame(self, tag):
            return None

        def run(self, steps, until=None):
            res = game.run(steps, until=until)
            for n in game.written:
                (Path(savedir) / n).write_bytes(b"x" * so.SAVE_FILE_BYTES)
            if tamper:
                tamper()
            return res

    monkeypatch.setattr(sol, "Session", FakeSession)
    monkeypatch.setattr(sol, "SAVE_VERIFY_S", 0.5)
    return made


def _saved_dir(tmp_path):
    for i, n in enumerate(OWNER):
        p = tmp_path / n
        p.write_bytes(b"o" * so.SAVE_FILE_BYTES)
        os.utime(p, (1_000_000 + i, 1_000_000 + i))
    return tmp_path


def test_save_game_happy_path_reports_ok_with_the_file(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    _fake_session(FakeGame(OWNER), d, monkeypatch)
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert r.ok and r.file == "bot dock 1" and r.protected_changed == []


def test_save_game_from_an_open_pause_menu_on_continue_uses_the_short_plan(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    g = FakeGame(OWNER)
    _fake_session(g, d, monkeypatch, start_state="pause_menu", start_row=0)
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert r.ok and r.plan.total == len(so.plan_save("bot dock 1", OWNER, start="pause_menu"))


def test_save_game_refuses_a_pause_menu_not_on_continue_and_presses_nothing(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    g = FakeGame(OWNER)
    _fake_session(g, d, monkeypatch, start_state="pause_menu", start_row=3)
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert not r.ok and "nothing pressed" in r.why and g.pressed == []


def test_save_game_refuses_a_start_screen_that_is_not_play(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    g = FakeGame(OWNER)
    _fake_session(g, d, monkeypatch, start_state="exit_prompt")
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert not r.ok and "exit_prompt" in r.why and g.pressed == []


def test_save_game_only_closing_back_failed_but_file_exists_is_ok_with_a_note(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    _fake_session(FakeGame(OWNER, back_closes_pause=False), d, monkeypatch)
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert r.ok and "pause menu did not close" in r.why


def test_save_game_reports_failed_when_a_protected_file_changed(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)

    def tamper():
        (d / "Cell A").write_bytes(b"changed")

    _fake_session(FakeGame(OWNER), d, monkeypatch, tamper=tamper)
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert not r.ok and r.why.startswith("FAILED") and r.protected_changed == ["cell a"]


def test_save_game_returns_a_failed_result_when_the_window_cannot_be_fronted(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    _fake_session(FakeGame(OWNER), d, monkeypatch, raises=RuntimeError("could not bring the game window to the front"))
    r = sol.save_game(1, "bot dock 1", savedir=d)
    assert not r.ok and "front" in r.why


def test_save_game_refuses_a_non_bot_name_and_an_owner_name(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    assert not sol.save_game(1, "my save", savedir=d).ok
    assert not sol.save_game(1, "cell a", savedir=d, allow_any_name=True).ok


def _no_telemetry(monkeypatch, tele=None):
    import types

    mod = types.ModuleType("telemetry")

    def open_for_window(h):
        if tele is None:
            raise ValueError("no telemetry")
        return tele, lambda: None

    mod.open_for_window = open_for_window
    monkeypatch.setitem(sys.modules, "telemetry", mod)


def test_load_save_without_telemetry_never_reports_ok(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    _no_telemetry(monkeypatch)
    _fake_session(FakeGame(OWNER), d, monkeypatch)
    r = sol.load_save(1, "Cell A", savedir=d, budget_s=0.4)
    assert not r.ok and r.why == "timeout"


def test_load_save_with_telemetry_life_reads_ok(tmp_path, monkeypatch):
    import types

    d = _saved_dir(tmp_path)
    tele = types.SimpleNamespace(read=lambda: types.SimpleNamespace(stage="s00a", life=10))
    _no_telemetry(monkeypatch, tele)
    g = FakeGame(OWNER)
    _fake_session(g, d, monkeypatch, tamper=lambda: setattr(g, "state", "play"))  # the load finished
    r = sol.load_save(1, "Cell A", savedir=d, budget_s=5.0)
    assert r.ok and r.stage == "s00a"


def test_load_save_returns_a_failed_result_when_the_window_cannot_be_fronted(tmp_path, monkeypatch):
    d = _saved_dir(tmp_path)
    _no_telemetry(monkeypatch)
    _fake_session(FakeGame(OWNER), d, monkeypatch, raises=RuntimeError("no front"))
    r = sol.load_save(1, "Cell A", savedir=d)
    assert not r.ok and "no front" in r.why


def test_new_game_relaunch_refuses_without_allow_close_and_touches_nothing(monkeypatch):
    called = []
    monkeypatch.setattr(sol, "_close_game", lambda: called.append("close"))
    r = sol.new_game()
    assert not r.ok and "refusing to close" in r.why and called == []
    assert not sol.new_game(via="relaunch", allow_close=False).ok and called == []


def test_cli_new_relaunch_needs_close_flag(monkeypatch, capsys):
    monkeypatch.setattr(sol, "saved_games_dir", lambda: Path("."))
    called = []
    monkeypatch.setattr(sol, "new_game", lambda *a, **k: called.append((a, k)))
    assert sol.main(["x", "new", "--go"]) == 2
    assert called == [] and "--close" in capsys.readouterr().out
