# Save operations: menu recognition, save, load, new game

Status: tooling WRITTEN; menu recognition PARTIALLY VERIFIED on real frames; the live driver was NEVER RUN (NOT
IMPLEMENTED as a verified capability). Load game and the main menu are UNVERIFIED: no frame of either exists.
Everything below is labelled with the allowed evidence labels only.

Files: `agent-eval/live/menu_state.py` (pixel classifier), `agent-eval/live/save_ops.py` (plans, name rules, row order,
plan executor with injected IO), `agent-eval/live/save_ops_live.py` (live driver), tests
`tests/agent_eval/test_menu_state.py` and `test_save_ops.py` (all SYNTHETIC).

## What was seen, and where

| Fact | Label | Source |
|---|---|---|
| Escape opens the pause menu; cursor starts on row 0 (Continue) | VERIFIED | live helper frames, human recording |
| Pause menu rows, top to bottom: Continue, Load game, Save game, Video/sound options, Controller options, Quit to main menu; title shows the area name | VERIFIED | live frames |
| Down, Down, Return from the pause menu opens the SAVE GAME list | VERIFIED | live helper frames |
| Save list: new-entry row on top ("<area> <letter>_"), editable; Backspace removes, letters append, no shift = lower case | VERIFIED | live frames |
| Save list order: existing saves below the new-entry row, newest first | PARTIALLY VERIFIED | four file modification times only (Cell b 06:44, Cell A 05:16, Tank hangar C 01:15, Armory A 00:14); ties and more than ten saves never seen |
| Return with a free name saves and returns to the pause menu with Save game highlighted | VERIFIED | live helper frames (the typed name appeared as an 8192-byte file) |
| Return with an existing name shows "Game with the same name already exists. Overwrite?" with Yes / No | VERIFIED | human recording (the prompt and its text) |
| Overwrite prompt: Yes is highlighted first | PARTIALLY VERIFIED | human recording only; never seen from the driver |
| Overwrite prompt: which key moves the highlight, and what follows Yes or No | UNVERIFIED | never seen; the driver never overwrites |
| "Quit to main menu" shows "Do you want to save current game data before exit?" Yes / No | VERIFIED | human recording (left open for hours) |
| Exit prompt: Yes is highlighted first | PARTIALLY VERIFIED | human recording only |
| Exit prompt: the key that moves the highlight to No (DPAD_RIGHT assumed), and the screen after Yes or No | UNVERIFIED | never seen; `plan_new_game` from play is UNVERIFIED end to end |
| After a save, how the pause menu closes (BACK assumed) | UNVERIFIED | no frame of the closing step |
| Load game list: layout, title, whether there is a confirmation, scrolling past 10 rows, how the highlight behaves | UNVERIFIED | never captured; the list is assumed to look like the save list without the new-entry row |
| Main menu: layout, default row, what a launch shows | UNVERIFIED | never captured. All recordings start in play; boot frames are black |
| From a fresh launch, tapping EAST (Space) alone reaches the first area (telemetry stage s00a) in 20 to 126 s | VERIFIED | `reset.jsonl`, 9 logged launches, no menu is read on the way |
| Name field: length limit, whether a space can be typed, behaviour of Backspace on an empty field | UNVERIFIED | |
| Names containing a space type correctly with the Space key | UNVERIFIED | |

Save files are 8192 bytes in `<game folder>\SavedGames`, named exactly as typed.

## menu_state: how frames are classified

Input: a normalised 800x600 frame (`game_target.normalize`, same as the runners use), PIL image or ndarray.
No OCR. Output labels: `play, pause_menu, save_list, load_list, main_menu, name_entry, overwrite_prompt, loading, unknown`
plus `exit_prompt` (the quit prompt, added because it looks like the overwrite prompt but must never be answered the
same way).

Measured geometry (calibrated on real frames, kept outside the repo):
- highlight bar: flat teal about (74,199,165); prompt buttons about (73,209,197); other menu rows flat black;
- row bars are 23 px tall on a 40 px pitch starting at y=101; pause menu rows span x 203..599 (width about 396);
  list rows span x 56..744 (width about 688), ten slots; empty list rows are flat grey about (88,89,88) or dark;
- the prompt is a flat grey panel (about rgb 31) x 126..674, y 216..380, with the teal button on the left (Yes) or right (No).

Decision rules: a flat grey panel with a teal button is a prompt (overwrite when list bars show above it, exit
otherwise); one wide teal bar with at least three flat bars around it is a list; one 340..460 px teal bar with at least four
black bars is the pause menu, or `main_menu` when everything outside the menu box is black (a geometry GUESS,
UNVERIFIED); a black frame is `loading`; everything else is `play` by exclusion (cutscenes, codec screens, a Windows
overlay and fade frames also read `play`, so a caller that needs "really in game" must also use telemetry).
- `save_list` vs `load_list`: the first glyph of the title (S has ink in its top-right third, L does not). Verified on the
  real SAVE GAME title only; L is exercised by SYNTHETIC glyphs. When the title cannot be read, `classify_menu(frame,
  expect="load_list")` returns the expectation.
- `name_entry`: the save list whose top row ends in the `_` edit cursor. It flickers with the cursor, so plans treat
  `save_list` and `name_entry` as one screen (`menu_state.matches`).

Check on a real recording (human run, 1304 frames sampled every 15 s, 2026-12-11): 1089 play, 167 exit_prompt (the
quit prompt that was left open), 34 save_list, 3 name_entry, 11 pause_menu, and no frame classed as a list or menu that
was not one when looked at by eye (11 pause menu frames and a sample of prompt frames were checked; the other list
frames were not all looked at, so this is PARTIALLY VERIFIED).

Expectation grammar used by plan steps: `a|b` any of, `state@row` highlighted row (rows past the last slot count as the
last slot: UNVERIFIED), `state#yes` / `state#no` highlighted prompt button. `matches` never raises (a malformed string matches nothing). Float frames
(0..1 or 0..255) are converted to uint8 by `as_array`; other dtypes are rejected (`classify_menu` then reads `unknown`).
The highlight test is done in signed arithmetic (an earlier uint8 version wrapped and accepted any blue-cyan pixel; fixed,
SYNTHETIC regression test).

## save_ops: plans

`Step(button, expect, timeout_s)`. Tokens: `KEY:<c>` types one character (mapped to a spare button by
`assign_keys`), `REPEAT:EAST` taps EAST until the `until` callback of `run_plan` says done. `run_plan` REFUSES a REPEAT
step when no `until` is given (nothing is pressed), because the menu state alone would end the wait on the first splash
frame (`play` is by exclusion). It also validates every `expect` string before the first key
(`menu_state.validate_expect`), and a classifier that raises or returns None reads as `unknown`.

- `plan_save(name, existing_names, allow_overwrite=False, start="play")`: BACK, DOWN, DOWN, START, 24 x NORTH (Backspace),
  one `KEY:` per character, START, BACK. Typed keys are not verified one by one (a dropped character shows only in the
  final file-name check). Refuses an existing name (case-insensitive) unless `allow_overwrite=True` (then two steps answer
  the overwrite prompt, START while the highlight reads Yes, UNVERIFIED: the flow after Yes was never seen; the live
  driver never uses it), and
  refuses the owner's saves (Armory A, Tank hangar C, Cell A, Cell b) always. Names: lower case letters, digits, single
  spaces, at most 24 characters (limit UNVERIFIED), at most 9 distinct characters.
- `plan_load(row_index, start="play")`: BACK, DOWN, START (load list), DOWN x row, START. ALL UNVERIFIED. Rows 0..9 only:
  a row past the last visible slot is refused (SaveOpsError; `load_save` returns ok=False) until scrolling of a list over
  ten saves has been seen live, because a clamped highlight cannot tell the wrong row from the right one.
- `plan_new_game(start="launch")`: `launch` is one `REPEAT:EAST` step (VERIFIED path, see above). `play` / `pause_menu`
  quit to the main menu, move the prompt to No (`exit_prompt#no` is required before the next START), then tap EAST
  (UNVERIFIED).
- `row_for(save_name, savedgames_dir)`: index in the load list, 0 = newest by modification time. The SAVE list has the new
  entry on top, so the same save sits one row lower there (`SAVE_LIST_OFFSET`). Every save shifts all older rows by one: never
  cache a row. `list_saves` ignores `desktop.ini`, `Thumbs.db` and dot files; any other file in the folder is counted as a
  save, so keep the folder free of other files. With more than ten saves the older ones cannot be loaded by row (see above).
- `run_plan(steps, press, grab, sleep, now, classify=..., abort=..., until=...)`: executes with injected IO (tested against a
  fake game). Each step needs two consecutive matching readings before its timeout; otherwise the run stops, presses BACK
  (never START) up to four times until play shows, and reports why. An overwrite or exit prompt that the step does not
  expect is never confirmed and ends the run at once; when the step expects the prompt but another highlight, the run keeps
  polling (the highlight can lag a frame) and fails only at the timeout. The default classifier is `menu_state.read_menu`
  (a missing frame reads `unknown`).

## save_ops_live: the live driver (never run)

`load_save(h, name)`, `save_game(h, name=None)`, `new_game(h=None, via="relaunch", allow_close=False)`. A window that
cannot be brought to the front returns a failed result (no key pressed), it does not raise. Input only through
`KeyboardMouseAdapter` + `LatchedOutput`, armed first, window from `game_target.get('stock')`, `bring_to_front`; extra
keys as in the earlier helper: BACK = 27, NORTH = 8, START = 13, typed characters on spare buttons. Stops on the stop
file or focus loss. `save_game` requires the "bot " prefix unless `allow_any_name=True` (protected names are refused
regardless), snapshots the owner's save files (size, modification time) before and after (a changed, deleted or new owner
file is reported as FAILED), and checks that a file of that exact name and 8192 bytes appeared. If only the closing BACK
failed (the pause menu did not reach play) but the file is there, the result is ok with the note "pause menu did not close"
(synthetic tests cover the file check and the snapshot compare; `save_game` itself has never run). `load_save` waits for a stable play screen with life above zero from telemetry.
**`new_game(via="relaunch")` KILLS THE RUNNING GAME** (WM_CLOSE to every window of the stock exe, then a kill after 8 s;
unsaved progress is lost) and starts it again. It refuses (`ok=False`, nothing touched) unless `allow_close=True`; the CLI needs
`new --go --close`. Only use it when the person has said the running game may be closed. `via="menu"` (CLI `--menu`)
kills nothing but is UNVERIFIED. `new_game` relaunches (as the earlier fast-reset helper did) and stops when telemetry says stage s00a, life above zero and the screen reads play twice.
On a mismatch the last frame is written to `~/Aether-evidence/save-ops` (outside the repo).

Offline CLI (safe): `classify <png>`, `plan-save <name>`, `plan-load <name>`; a missing name prints usage and exits 2. Live
commands need `--go`; `new` also needs `--close` (relaunch) or `--menu`. The protected names in `save_ops.PROTECTED_NAMES` are the owner's current saves; edit them there.

## First live session checklist (a person present)

1. Copy the SavedGames folder somewhere safe first. Do not run with the owner's saves as the only copies.
2. `classify` a few frames the person saves by hand: Load game list, its first and last rows, a list with more than ten
   saves, the main menu, the launch screens. Add the findings here and fix the UNVERIFIED rows above.
3. Run `save_game` from play with a "bot ..." name, check the file and that the pause menu closes.
4. Run `load_save` on that bot save; if a confirmation or a scroll behaviour shows up, the run aborts and keeps a frame: adapt `plan_load`.
5. Only then use `new_game` and the load driver from other skills.

## Known limits

- `new_game(via="relaunch")` closes the game by force; `load_save` without telemetry cannot confirm life and reports a timeout, never ok.
- Tests of `save_game`, `load_save` and `new_game` use a fake Session (SYNTHETIC); no key has been sent by the driver.
- Classifier calibrated on one build, one window size, one recording session.
- `play` is by exclusion; a cutscene, a codec screen and a Windows overlay over the game also read `play`.
- Typing a name depends on the 24 Backspace presses clearing the default text; if the field is longer the saved name
  has leftover characters (the file-name check catches it, a name that collides with an existing save would show the
  overwrite prompt and the run backs out).
