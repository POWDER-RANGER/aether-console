# What still needs a live test on the MSI

Written 2026-12-22 for `main` after every open branch was merged. Everything below passed offline tests only. Start at
the top: the first check decides whether the rest can mean anything. Checks 3 to 6 do not depend on each other.

| # | Check | Passes when |
|---|-------|-------------|
| 1 | Open the console, start MGS1 from the library, play with the DualSense for two minutes. Then hold the touchpad's top right for 3 s, and take the game back with a stick | Snake follows the controller; the AI moves Snake; taking back works at once |
| 1b | The AI's moves in MGS1 with the DualSense on: `python scripts\pad_turn_kit.py install <game folder>` with the game closed, then `check` at the title menu (`game-packs/mgs1/pad-turn/README.md`) | `heard the AI: YES` and the menu moves; afterwards the DualSense moves it too. Without this the AI's moves do nothing in MGS1 |
| 2 | Let the AI play the Dock, then `python scripts\run_report.py` | The report has a line for the run. A pass is reaching the next stage under AI control; none has been recorded yet |
| 3 | Cradle: `scripts\check_ai_pad.py` first, then the seven steps, both in `engineering/CRADLE.md` | The check names a pad and a confirm button the game takes; the steps as written there |
| 4 | Epic and Rocket League: the steps in `engineering/EPIC.md`, starting offline | As written there. Stop at the first anti-cheat message |
| 5 | VR Missions: the session in `training/mgs_vr/README.md`. The speed tool waits for the owner's go | Restart steps and a read-only profile are written down |
| 6 | Rocket League training: `training/rocket_league/setup.ps1`, then the folder's tests. It installs into its own folder and waits for the owner's go | The tests pass on Windows |
| 7 | In the console with MGS1 picked, ask "when does the lift come?" and "where are the guards?" | The answer names its source and says it cannot see where you are |
| 8 | With Snake moving on the Dock: `python -m aether.cli_ext bench capture --seconds 60 --process mgsi.exe` | `new_per_second` is near 30 and `repeats_per_new` is above 1 |
| 9 | `python -m aether.cli_ext bench inference --backend ollama --calls 5` | Warm calls take about 1.6 s, not 5.8 s |
| 10 | `python -m aether.press_effect --process mgsi.exe --button DPAD_DOWN --roi x0,y0,x1,y1 --trials 20` in a menu, with the part of the picture that moves as the ROI (`docs/protocols/E-11.md`) | Most trials say `landed`; send back the median |
| 11 | `python scripts\record_inputs.py record --capture screen --overlay --seconds 60` while playing, then `python scripts\record_inputs.py sync <folder it prints>`. It needs `pygame-ce` | The overlay lights the button you press, and sync finds frames with an input held |

Checks 8 to 11 write counts and timings under `evidence\` or a private folder in your user folder. Do not commit game
pictures or recordings.
