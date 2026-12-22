# Epic Games Launcher and Rocket League in the console

The library has three Epic cards:

- **Epic Games Launcher** opens Epic's own window in the viewport: library, updates, repairs and sign-in.
- **Rocket League** starts the game with its anti-cheat, for online play. The player plays; the AI player stays off.
- **Rocket League, offline** asks Epic to start it without the anti-cheat. The AI player can take over.

Each docks the game's window when it appears.

## How it works

- `scripts/game_catalog.py` finds the game in Epic's records: the old `LauncherInstalled.dat`, and `installations.jsonl` from the launcher Epic previewed in October 2026, which no longer writes the old file. That format is taken from other projects' reports of it, not from Epic. The launcher is whatever program Windows has registered for `com.epicgames.launcher://` links.
- `scripts/store_dock.py` decides what the viewport shows. While a game is awaited, Epic's own window is shown if it opens, so an update or sign-in is visible. The game's window takes over when it appears, also when it was started from Epic's menu. A window is accepted only when its program is the installed file.
- `scripts/outside_view.py` docks it: move, stack, minimize. Nothing else.
- `scripts/play_mode.py` decides whether the AI may play. It is the only place that does, so a better method replaces one function.
- `scripts/live_state.py` reads what the game says about itself, and `scripts/live_panel.py` shows it. See Live data.
- Æther never signs in to Epic, and never starts a game that was not picked.

## Online or offline: how the console knows

The console does not guess from the picture. It reads how the game was started, which Windows keeps for every process:

1. Is an anti-cheat running? `EasyAntiCheat_EOS` service, an `EasyAntiCheat*` or `*_EAC.exe` program. If so, or if Windows will not say, the AI stays off. A guarded game is not opened even to ask this.
2. Only without one: does the game's command line hold one of its offline switches, `-noeac` or `-rlbot`? If not, the AI stays off.

Then a second opinion that can only say no: if the game's own Stats API is on and reports a playlist that is not on the short offline list (season, exhibition, training, workshop, local), the AI stays off. The playlist numbers are a [community list](https://modifyapp.com) from October 2025, not Psyonix's, so an unknown number counts as online. Without the Stats API the first two checks decide alone. A match id is not used: a LAN match has one too.

Private matches that people join with a name and password run on Psyonix's servers and need the anti-cheat, so they count as online (playlist 6). The AI stays off there as well. For people to play against a bot, use a match on this PC: see Friends against Nexto.

The check runs when the AI is asked to take over and once a second while it plays. If the answer changes, the AI's turn ends, its virtual controller is unplugged and the player has control. When the AI is refused, the console says why and how to restart offline. `presence` in `/state` shows the current answer.

| Switch | What is known |
|---|---|
| `-noeac` | [Epic's help page](https://www.epicgames.com/help/c-37599050/c-42869540/how-to-enable-easy-anti-cheat-for-rocket-league-a16737879) gives it for starting without the anti-cheat. [Rocket League's announcement](https://www.rocketleague.com/news/easy-anti-cheat-comes-to-rocket-league-on-pc-today) (April 28, 2026) says the anti-cheat "is required for online play on PC" |
| `-rlbot` | The [RLBot FAQ](https://rlbot.org/faq/) says it "simultaneously disables all online play". This is the lock RLGym and RLBot bots rely on |

The offline card asks for both. Epic's links are reported to accept extra switches (`&arg=`), but no official page says so, and Epic may drop them for this game. If it does, the game starts with the anti-cheat, the AI stays off, and the console points to Epic's own menu: three dots beside the game, **Launch without EAC**. That start is recognized too.

RLBot itself starts the Epic version by reading the sign-in code from the game's log and starting the game's file with it. The console does not do that: it would mean handling the player's sign-in. The command line also holds that code, so the console looks for the switches and keeps nothing else of it.

## Live data

In a proven offline start the console shows score, clock, the player's boost, the ball's speed and a small map of the pitch with every car. The AI player gets the same facts as one line of text with each picture, with directions from the driver's seat ("The ball is 30 degrees to the left, 22 m away"). Recordings keep them beside each picture. The AI still plays only through its virtual controller; nothing is sent to RLBot but the greeting it expects from a listener.

| Source | Gives | Needs |
|---|---|---|
| RLBot v5, `127.0.0.1:23234` | Cars, ball, boost, score, clock | RLBot running, and its message package `rlbot_flatbuffers` 0.19.0 in the console's Python. Neither is installed by the console |
| [Stats API](https://www.rocketleague.com/developer/stats-api), `127.0.0.1:49123` | The playlist | `PacketSendRate` above 0 in the game's `TAGame\Config\TAStatsAPI.ini` before it starts |

With either missing the console works as before, without that part.

Every game's source has the same three calls: `read()` gives a frozen dataclass or nothing, `brief()` gives the AI's line, `close()` ends it. A profile names its source in `live_state`. A test wraps the existing Metal Gear Solid memory reader in the same shape; its own code and profile are unchanged. A game with an anti-cheat never gets a memory-reading source.

## Anti-cheat

Checked 2026-12-22. [Epic](https://www.epicgames.com/help/c-37599050/c-32343914/a10791900): with it off, offline matches, training, LAN and replays work. [CCP's support page for another game that uses it](https://support.evevanguard.com/hc/en-us/articles/31322301357980-Easy-Anti-Cheat): it can block overlays and automation software that interact with a game the way cheats do. None of these pages says whether a keyboard hook or a window style change from outside is safe. So while an Epic card is selected or the game's window is open, `hands_off` is on, in both modes:

| Off | Why |
|---|---|
| Keyboard and mouse hooks (KeyGate) | A system-wide hook sees the game's input |
| Window style, parent and cursor changes | They alter the game's window or join its input queue |
| Memory reading, and game pictures over the control channel | They open the game's process or ask its window to draw |

What that costs: the keyboard always reaches the game, the window keeps its title bar, and the cursor may be hidden over the game during a match. It stays visible over the console, and the console never locks it.

Not proven: that the anti-cheat accepts moving the window and keeping it on top. Ordinary window managers do the same, but no official page confirms it. That is why the first live run is offline.

The AI player has no Rocket League training. It gets the picture and the general moves it has for other games, so expect it to drive badly.

## Live check on the PC

Run on Windows with this branch. Start offline. Stop at the first anti-cheat message and note its exact words. `/state` on the control channel shows `hands_off`, `presence`, `game` and `signal`; the `play_mode` event in the log gives the reason.

Before: in the game's video settings choose **Windowed**. In full screen or borderless the console leaves the window alone and says so.

1. Open the console. Expect: no game or launcher starts, and three Epic cards. If one says Unavailable, note the launcher version and whether `%LOCALAPPDATA%\com.epicgames.eglv2\installations.jsonl` exists.
2. Pick Epic Games Launcher with it closed. Expect: its window fills the viewport, the top bar and PR-REX panel stay visible, `hands_off` is true. Move the cursor and click in it with the touchpad.
3. Press PS. Expect: the library shows and Epic minimizes. Back to Game brings it back.
4. Pick Rocket League, offline. Expect: the game docks and `presence` is `OFFLINE · AI PLAYER ALLOWED`. If it says `ONLINE OR UNKNOWN`, quit the game at its menu, note the `play_mode` reason and go on with step 5.
5. With the launcher docked: three dots beside the game, Launch without EAC. Expect: the game takes over the viewport, Epic minimizes, and `presence` is `OFFLINE`. If it does not dock within a minute, note the program path of the game's window from Task Manager.
6. In an offline start, the player tries to queue for an online match. Expect: the game refuses. If it does not, stop: the offline proof is wrong. Also note whether menus, training and exhibition matches work with `-rlbot` and no RLBot running. If not, remove `-rlbot` from the profile.
7. Free play with the DualSense for two minutes. Expect: the game responds, sound stays on the headset, nothing is stretched, the controller graphic does not cover the game.
8. Hold the touchpad's top right for 3 s in free play. Expect: the AI takes over through its virtual controller. Any stick input takes it back, and the virtual controller leaves `joy.cpl`.
9. Click a console button with the mouse and come back. Then Controller Map, Browser, F11, Alt+Tab. Expect: the game makes room, comes back, and drops behind other programs; the cursor is never held.
10. Pick another game's card while it runs. Expect: refused by name. Quit the game. Expect: "closed" within about 20 s, `hands_off` false, and `Keyboard to game: OFF` is back, unless Epic's window came forward and docked.
11. Pick Rocket League and stay in free play. This start has the anti-cheat on, so do it only if 1 to 10 passed without an anti-cheat message and the player agrees. Expect: it docks, `presence` is `ONLINE OR UNKNOWN`, the 3 s hold is refused with the reason, and no virtual controller appears. Close the console. Expect: the game keeps running at its old place and size.
12. Only if 11 passed, and only when the player chooses to: one casual match with their own controller.

### Live data

13 needs the player's yes, because it installs RLBot on the PC. The game's file in 14 is backed up first.

13. Install RLBot v5 from [rlbot.org](https://rlbot.org) (its server and message package are MIT licensed; the server includes a closed library, Bridge.dll). Note the version. In the console's Python: `python -m pip install rlbot_flatbuffers==0.19.0`. Start RLBot, pick Rocket League, offline, and play an exhibition match. Expect: score, clock, boost and the map appear within a few seconds, match the game, and disappear when it closes. Check that a ball on the driver's right is on the right in the AI's line in the run's `steps.jsonl`.
14. Copy `TAStatsAPI.ini` beside itself, set `PacketSendRate=10`, restart the game offline. Expect: the AI is still allowed in free play and exhibition. If it is refused, note the playlist number in the reason. Put the copy back if the game complains.
15. Step 12 with 14 done: note the playlist number the casual match reports, from the log's `play_mode` reason or the Stats API. The start alone already keeps the AI off there.

### Friends against Nexto

No online match and no account at risk: the match runs on this PC with online play disabled. [RLBot's FAQ](https://rlbot.org/faq/) calls Nexto its best bot, around Grand Champion level, and ships it in its bot pack. [RLBot's LAN guide](https://wiki.rlbot.org/v5/miscellaneous/lan-setup/) gives Parsec split-screen as one way for friends to join. RLBot drives Nexto itself, so the console's AI player and virtual controller are not involved.

Needs 13, the bot pack from RLBot's own window, and Parsec on both PCs. Each is an install, so each waits for the player's yes.

16. Alone first: start a 1v1 against Nexto from RLBot's window, then open the console and pick Rocket League, offline. Expect: the running game docks and no second one starts, `presence` is `OFFLINE`, the map shows both cars, and Nexto plays without the console's AI being on.
17. Quit that match to the menu. The friend joins the Parsec room with a controller. Start a new match with Nexto on one team, and the friend presses Start to join as a split-screen player. Expect: the friend and the player can play Nexto, and the friend's controller does not move the console or take the AI's seat. Note any delay the friend feels.
18. Look at the console's map and boost with two people in: "you" is the first person in RLBot's list. Note who that is.

## Evidence

| What | Label |
|---|---|
| Finding installs, choosing the window, waiting, switching, closing, hooks off, AI allowed offline and refused otherwise | PARTIALLY VERIFIED: SYNTHETIC tests |
| Moving, stacking, minimizing and restoring another program's window, its style unchanged | PARTIALLY VERIFIED: Windows CI, stand-in window |
| Reading a process's start switches from Windows | PARTIALLY VERIFIED: Windows CI, stand-in process |
| Live data: reading, showing, telling the AI, dropping out when a source is missing or silent, a non-offline playlist stopping the AI | PARTIALLY VERIFIED: SYNTHETIC servers |
| RLBot's real message format | PARTIALLY VERIFIED: `rlbot_flatbuffers` 0.19.0 on Linux, messages made by the test. Skipped in CI, which does not install it |
| Live data from a running game, the playlist numbers, Nexto and Parsec | UNVERIFIED |
| That Epic passes the switches on, and that they lock online play | UNVERIFIED |
| The real launcher and game, sound, controller, anti-cheat | UNVERIFIED |
