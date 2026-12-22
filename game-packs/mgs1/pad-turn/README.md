# Hand Metal Gear Solid's controller to the AI and back

A small `dinput.dll` that sits beside `mgsi.exe`. On the AI's turn the game reads the AI's moves. The rest of the time it
reads the player's controller, untouched. Both can stay connected.

State: UNVERIFIED with Metal Gear Solid. It is tested with a stand-in game under Wine and on Windows.

## Why the game ignored the AI

Metal Gear Solid [selects the first controller it finds at startup](https://www.pcgamingwiki.com/wiki/Metal_Gear_Solid:_Integral)
and stays with it. In the run of 2026-12-22 the DualSense was listed twice ahead of the AI's virtual pad, and 117 AI moves
did nothing. Changing the order in `dixi.ini` or plugging the pad in earlier would only move the problem: the game would
then ignore the player.

A second cause may sit on top: "confirm" pressed the bottom button. By the game's default layout and GOG's wrapper that is
first person view, and the left button (WEST) confirms, so the game's profile says so. The check below tries that one first
and then the others.

## How it works

1. The console's Governor sends each AI frame to the virtual pad as before, and `src/aether/control/pad_turn.py` puts the
   same frame in a small block of shared memory with the game's process number.
2. The DLL passes every call on to the `dinput.dll` that GOG ships (renamed `dinput_next.dll`). While the block says it is
   the AI's turn in this process, the controller the game already holds answers with that frame.
3. At every change of hands the game first reads about 40 ms of nothing pressed, so no button can stay down.

It ends the AI's turn by itself when the console has not refreshed the block for 250 ms. Nothing waits in a queue: the
block holds one frame, and a takeback replaces it.

The DLL adds no device and no driver, opens no other process and writes no file (see the log below).

| Considered | Why not |
| --- | --- |
| `dixi.ini` | It maps buttons for each controller. Nothing in it chooses between two |
| HidHide | A driver, and it would hide the DualSense from the console too |
| Plugging the AI's pad in first | The game then listens to the AI's pad for the whole session |
| **This DLL** | Changes hands while the game runs, and goes away when its file does |

## Install, check, undo

Use Æther's own copy of the game, with the game closed:

```powershell
python scripts\pad_turn_kit.py check   C:\path\to\the\game
python scripts\pad_turn_kit.py install C:\path\to\the\game
python scripts\pad_turn_kit.py undo    C:\path\to\the\game
```

`check` is the whole live test in one run. It puts the switch in, waits for you to start the game, and asks for DOWN on the
DualSense. Then it presses one button at a time as the AI, says for each whether the game read it and whether the menu
moved, and asks for DOWN on the DualSense again. When you close the game it takes the switch out and leaves the folder as
it was. `install` keeps the switch in, and leaves copies of the files it touches in a `backups` folder beside the game.

| What `check` shows | What it means |
| --- | --- |
| `dinput.dll` is not in the game folder | The game does not load the file beside it |
| `game read it: NO` for every button | The game had no controller when it started, or reads it another way |
| `game read it: YES`, menu moved for DPAD_DOWN, and the DualSense works before and after | Fixed |
| `game read it: YES`, nothing moved for any button | The game takes its moves from somewhere else |
| `confirm` names another button than the profile | Put that button in the profile's `ai_pad.buttons` |

For more detail, make an empty file named `pad_turn.log` beside the game before it starts. The DLL then appends which
controllers it was shown, which one it opened and every change of hands. Without that file it writes nothing.

## Limits

- One controller has to be connected when the game starts. With none, the game has no slot to hand over.
- If the DualSense is on USB and Bluetooth at once, the game still takes whichever Windows lists first.
- The AI's button numbers follow GOG's order for an Xbox pad. The wrapper gives a DualSense another order, by its labels, so
  the AI and the player confirm with different buttons. `ai_pad.buttons` in the game's profile accounts for that.

## Build and test

```sh
sudo apt-get install gcc-mingw-w64-i686 wine wine32:i386
game-packs/mgs1/pad-turn/build.sh /tmp/pad-turn
PYTHONPATH=src PAD_TURN_BUILD=/tmp/pad-turn python -m pytest tests/pad_turn
```

After a change to the source, copy the new `dinput.dll` here and refresh `SHA256SUMS`.
