# Epic Games Launcher and Rocket League in the console

The library has two Epic cards. **Epic Games Launcher** opens Epic's own window in the viewport: library, updates, repairs and sign-in. **Rocket League** asks Epic to start the game and docks the game's window when it appears.

## How it works

- `scripts/game_catalog.py` finds the game in Epic's records: the old `LauncherInstalled.dat`, and `installations.jsonl` from the launcher Epic previewed in October 2026, which no longer writes the old file. That format is taken from other projects' reports of it, not from Epic. The launcher is whatever program Windows has registered for `com.epicgames.launcher://` links.
- `scripts/store_dock.py` decides what the viewport shows. While a game is awaited, Epic's own window is shown if it opens, so an update or sign-in is visible. The game's window takes over when it appears, also when it was started from Epic's menu. A window is accepted only when its program is the installed file.
- `scripts/outside_view.py` docks it: move, stack, minimize. Nothing else.
- Æther never signs in to Epic, and never starts a game that was not picked.

## Anti-cheat

Checked 2026-12-22:

- [Rocket League's announcement](https://www.rocketleague.com/news/easy-anti-cheat-comes-to-rocket-league-on-pc-today) (April 28, 2026): Easy Anti-Cheat "is required for online play on PC". It looks for cheating and botting.
- [Epic's help page](https://www.epicgames.com/help/c-37599050/c-42869540/how-to-enable-easy-anti-cheat-for-rocket-league-a16737879): Epic always starts the game with it on. To start without it: Epic library, three dots beside the game, **Launch without EAC**. Offline matches, training, LAN and replays work that way.
- [CCP's support page for another game that uses it](https://support.evevanguard.com/hc/en-us/articles/31322301357980-Easy-Anti-Cheat): it can block overlays and automation software that interact with a game the way cheats do.

None of these pages says whether a keyboard hook or a window style change from outside is safe, so the console does neither. While an Epic card is selected, or the game's window is open at all, `hands_off` is on:

| Off | Why |
|---|---|
| Keyboard and mouse hooks (KeyGate) | A system-wide hook sees the game's input |
| Window style, parent and cursor changes | They alter the game's window or join its input queue |
| AI player and its virtual controller | Automation. Off offline too: the console has no proven way to tell the two modes apart |
| Recorder, and game pictures over the control channel | They read the game's memory or ask its window to draw |

What that costs: the keyboard always reaches the game, the window keeps its title bar, and the cursor may be hidden over the game during a match. It stays visible over the console, and the console never locks it.

Not proven: that the anti-cheat accepts moving the window and keeping it on top. Ordinary window managers do the same, but no official page confirms it. That is why the first live run is offline.

## Live check on the PC

Run on Windows with this branch. Start offline. Stop at the first anti-cheat message and note its exact words. `/state` on the control channel shows `hands_off`, `game` and `signal`.

Before: in the game's video settings choose **Windowed**. In full screen or borderless the console leaves the window alone and says so.

1. Open the console. Expect: no game or launcher starts. The Epic shelf shows two cards, `Open` and `Play`. If either says Unavailable, note the launcher version and whether `%LOCALAPPDATA%\com.epicgames.eglv2\installations.jsonl` exists.
2. Pick Epic Games Launcher with it closed. Expect: its window fills the viewport, the top bar and PR-REX panel stay visible, `hands_off` is true. Move the cursor and click in it with the touchpad.
3. Press PS. Expect: the library shows and Epic minimizes. Back to Game brings it back.
4. In Epic: three dots beside the game, Launch without EAC. Expect: the game takes over the viewport and Epic minimizes. If it does not dock within a minute, note the program path of the game's window from Task Manager.
5. Free play with the DualSense for two minutes. Expect: the game responds, sound stays on the headset, nothing is stretched, the controller graphic does not cover the game.
6. Click a console button with the mouse and come back. Expect: the button works, the game stays in the viewport, the cursor is never held.
7. Hold the touchpad's top right for 3 s. Expect: "The AI player stays off". No virtual controller appears in `joy.cpl`.
8. Controller Map, Browser, F11, Alt+Tab. Expect: the game makes room, comes back, and drops behind other programs.
9. Pick another game's card while it runs. Expect: refused by name. Quit the game. Expect: "closed" within about 20 s, `hands_off` false, and `Keyboard to game: OFF` is back, unless Epic's window came forward and docked.
10. Close Epic to the tray, then pick Rocket League and stay in free play. This start has the anti-cheat on, so do it only if 1 to 9 passed without an anti-cheat message and the player agrees. Expect: it starts and docks. Close the console. Expect: the game keeps running at its old place and size.
11. Only if 10 passed, and only when the player chooses to: one casual match with their own controller.

## Evidence

| What | Label |
|---|---|
| Finding installs, choosing the window, waiting, switching, closing, hooks off | PARTIALLY VERIFIED: SYNTHETIC tests |
| Moving, stacking, minimizing and restoring another program's window, its style unchanged | PARTIALLY VERIFIED: Windows CI, stand-in window |
| The real launcher and game, sound, controller, anti-cheat | UNVERIFIED |
