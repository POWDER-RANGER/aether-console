# Retro arcade

Free, offline Game Boy games inside Æther, with cheat codes and twists you switch while you play, and an AI player you can hand the pad to.

Status: PARTIALLY VERIFIED

Checked on Linux, without a sound card or a real controller. Docking in the console, the DualSense and sound on the MSI are UNVERIFIED.

## What you get

- A **Retro arcade** shelf in the Game Library with three free games. **Get it free** downloads one game file when you press it. **Play** starts it. Nothing downloads or starts by itself, and there is no default game.
- The picture on one side and the switches beside it. The panel never covers the picture, at any window size.
- Cheats for each game, written as Game Genie codes or as memory values that are held.
- Twists that work on every cartridge: mirror world, upside down, reversed controls, slow motion, double speed, two color looks and a chaos mode that picks a twist by itself.
- Rewind, fast forward, and one saved spot for each game.
- **AI player drives** and **Tag team with the AI** for Libbet and the Magic Floor.

## The games

| Game | Author | License | File |
| --- | --- | --- | --- |
| Libbet and the Magic Floor | Damian Yerrick | zlib | 32 KB |
| Tobu Tobu Girl | Tangram Games, music by potato-tan | MIT, with CC BY 4.0 art, sound and music | 256 KB |
| Carazu | Martin Holtkamp | GPL 3.0 | 256 KB |

The files come from the Homebrew Hub collection on GitHub, pinned to one commit. A download that does not match the tested size and SHA-256 is thrown away. No game file is in this repository, and a test keeps it that way.

`.gb` and `.gbc` files you own or made yourself go in the `my cartridges` folder and show up on a shelf of their own.

## Controls

| Controller | Keyboard | What it does |
| --- | --- | --- |
| D-pad or left stick | Arrows | Move |
| Cross | X | A |
| Circle or Square | Z | B |
| Options | Enter | Start |
| Create | Backspace | Select |
| L1, R1 | Page Up, Page Down | Choose a switch |
| Triangle | Space | Turn it on or off |
| L2 (hold) | R (hold) | Rewind |
| R2 (hold) | Tab (hold) | Fast forward |
| L3, R3 | F5, F9 | Save, load |

A click on a switch works too. The game never takes the mouse. The touchpad gestures belong to the console: they hand a retro game to its AI player and take it back.

## What counts as clean

Every finished level is written to `results.jsonl` with who played and what helped. A try is **clean** only when no cheat, helping twist, rewind, loaded save or fast forward was used since that try began. The color looks do not count as help. An AI pass with a cheat on is stored as helped and never as clean.

## The AI player

It uses the same Governor as the console's other AI player: a grant you give, human-like motor limits, STOP, and an end to the grant when the window loses focus or you press any playing button. Its pad exists only inside the emulator, so no other program can see it. It reads the game's memory, not the screen, and it never looks ahead in a copy of the running game.

Measured with `python scripts/bench/retro_ai.py`, 32 games of Libbet with no cheats:

| Measure | Result |
| --- | --- |
| Games finished, all five floors | 31 of 32 |
| Floors passed | 158 of 160, all clean |
| Game time for a finished game | 302 to 438 seconds |

The one it did not finish drew a floor that nobody can finish: the game sometimes puts the door behind a dead end, and on that floor no move leads onto a dead end either. The AI makes every track, then gives the pad back and says why.

## Tag team

You and the AI player share one pad and swap it every 20 to 30 seconds. You go first.

- The bar at the top of the panel shows whose turn it is. The last three seconds count down with a beep and a short rumble, and the swap has its own beep and rumble.
- Any playing button grabs the pad in the middle of the AI's turn and starts a full turn for you.
- The AI waits until your fingers are off the buttons, so a swap never cuts off a move you are holding.
- The clock stands still in menus and between floors.
- The panel counts the tracks each of you made. A floor you pass together is stored as passed by both, with the mode and the tracks, and it is clean under the same rules as any other.

Switching it on is what lets the AI take its turns. Each turn is a new grant that ends with the turn. STOP, another window in front, a hidden game, the console's touchpad gesture or an AI player that gives up ends the tag team, and only you can switch it on again.

Measured with `python scripts/bench/retro_ai.py --tag-team --games 16 --most-seconds 1200` and a stand-in player who presses random directions: 16 of 16 games finished and 80 of 80 floors passed, every floor by both. That shows the swaps work and that the AI recovers from a bad partner. It says nothing about playing with a person.

## Your own codes

Put codes in `my codes/<game id>.txt`, one cheat per line, with an optional name in front:

```text
Extra lives = 00A-17B-C49
Always full = 01634AC1, 01634BC1
```

Six or nine digits are a Game Genie code, eight digits a GameShark code. A line that cannot be read is named in the panel and skipped.

Cheats are for offline, single player cartridges only. Nothing here touches another program's memory or any online game.

## Where things are

Everything lives in `%LOCALAPPDATA%\AetherGameCompanion\retro`, or in the folder named by `AETHER_RETRO_HOME`: `games`, `my cartridges`, `my codes`, `saves`, `runs` and `results.jsonl`.

| Path | What it does |
| --- | --- |
| `scripts/retro_shelf.py` | The shelf, downloads and folders |
| `scripts/retro_machine.py` | Emulator, cheats, twists, rewind and the clean record |
| `scripts/retro_ai.py` | The AI player and its Governor path |
| `scripts/retro_tag.py` | Tag team: turns, the clock and the tally |
| `scripts/retro_play.py` | The window |
| `scripts/bench/retro_ai.py` | The measurement above |

## Installing

```powershell
python -m pip install pyboy==2.9.1
```

That downloads about 17 MB from PyPI: PyBoy (12.1 MB), the SDL 2 files (4.1 MB) and PySDL2 (0.6 MB). Without it the shelf stays visible and says what is missing.

## Why PyBoy

- It runs inside Python, so cheats, rewind, results and the AI's pad need no second program and no network port.
- It has ready Windows and Linux packages, and its LGPL license fits an MIT project that uses it as a library.
- RetroArch covers far more consoles and is the likely next step for NES and SNES homebrew. It is a much larger install and every core has its own license; the Snes9x cores do not allow commercial use.
