# MSI checklist for PR 3 (about 25 minutes)

Six checks that only the MSI can answer. Each needs the game and a person at the keyboard; none needs a Claude
session. Run them in order, in PowerShell, in the aether-console folder.

Setup, once:

```powershell
git fetch origin claude/project-thread-a7o3zp
git checkout claude/project-thread-a7o3zp
pip install -e . --no-deps --no-build-isolation
```

| # | Command | Pass looks like | Send back |
|---|---------|-----------------|-----------|
| 1 | `python scripts\ranger_console.py`, close it, then `python scripts\aether_console.py` | Both open a window titled "Æther Console", larger than before, text sharp on every monitor you drag it to | Pass or fail; a screenshot if anything is blurry or cut off |
| 2 | `python scripts\aether_console.py --developer-input-check`, launch MGS from the library, click the game, press "Demo: one step right" | Status line reads "Preflight • Pad: ... • Output: keyboard, 11 keys ..."; Snake steps right | The status line text, and whether Snake moved |
| 3 | `python scripts\aether_console.py --dock`, then again with `--mirror` | `--dock`: game fills the play view at 4:3, not stretched. `--mirror`: picture fills the play view, the real game window stays 800x600, keys still reach the game, console stays on top | Pass or fail for each flag |
| 4 | `python scripts\aether_console.py --pad`, launch MGS | Preflight says the pad was made after the game started. Check whether the game responds to the pad at all | Yes or no: does the game read the pad |
| 5 | With MGS running and Snake moving on the Dock: `python -m aether.cli_ext bench capture --seconds 60 --process mgsi.exe` | The printed `pictures` block shows `new_per_second` near 30 and `repeats_per_new` above 1 | The `pictures` block (six numbers) |
| 6 | `pip install pygame-ce`, then `python scripts\record_inputs.py record --capture screen --overlay --seconds 60` with MGS running and the DualSense connected; play the Dock; then `python scripts\record_inputs.py sync <folder it prints>` | Input line says "pad via SDL"; the overlay lights the button you press (Cross lights SOUTH and crouches); sync prints a frame count with "with an input held" above 0 | The two printed lines, and any button that lit the wrong spot |

Notes:

- Check 2 sends one real key press to the game; STOP and the player takeover work as before.
- Check 5 grabs as fast as the machine allows, so `repeats_per_new` depends on grab speed; `new_per_second` is the
  game's own frame rate while the scene moves. `none_frames` counts grabs where Windows reported no change.
- Check 5 writes a small JSON record under `evidence\E-07\` with counts and timings only, no pictures. No game files
  or recordings leave the MSI.
