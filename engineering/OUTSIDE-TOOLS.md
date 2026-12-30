# Outside tools for the AI player

Research and one trial, 2026-12-22. Everything is judged by one measure: does the AI player pass more levels. Only free
tools that run on the PC were considered. Tools the project already has or is testing (NitroGen, Cradle, OpenSpeedy) are
left out, and so are emulators.

## Where the AI player was held back

| Spot | What the code did | State |
|---|---|---|
| Sending | Every move was held about 0.54 s too long, and the next picture was taken while it was still held | Fixed here |
| Measuring | No level could be attempted without the MSI, the game and a person | Practice levels, here |
| Choosing | One move for each look, and the player stands still while the model thinks | Open |
| Seeing | The game's own position is read and logged, but never used to judge progress | Open |
| Learning | `bot_memory` stores the model's own "closer" as the outcome, so a wrong opinion is learned as fact | Open |
| Recognizing places | Two scenes are compared as 24 x 18 grey thumbnails | Open |

Papers from November and December 2026 agree on the third row: AutoPILOT (arXiv 2611.28202) went from 38% to 69% real-time
success over an earlier harness mainly by letting one model call start a controller that keeps playing. JoyTwin (2612.07498)
and ViCoR (2611.18723) act while the slow model thinks. Those used larger models than the one here.

## Picks, in order

| # | Tool | What it fixes | Licence | Cost |
|---|---|---|---|---|
| 1 | [ViZDoom](https://github.com/Farama-Foundation/ViZDoom) 1.3.3 (Nov 2026) | Real levels to pass or fail, with no game and no person | MIT; its engine and the Freedoom art carry their own | 36 MB download with its two libraries, about 85 MB on disk, no video memory |
| 2 | [Gemma 4 E4B drafter](https://huggingface.co/ggml-org/gemma-4-E4B-it-GGUF) (`mtp-gemma-4-E4B-it-Q8_0.gguf`) | Shorter thinking time for the same answers | Apache-2.0 | 99 MB file, somewhat more than that in video memory. Needs a llama.cpp with `--spec-type draft-mtp` |
| 3 | [DINOv2 small](https://huggingface.co/facebook/dinov2-small) through [ONNX Runtime](https://onnxruntime.ai) 1.32 | Knowing a place again from another angle, for `bot_memory` and `demo_memory` | Apache-2.0; MIT | 24 MB model and 17 MB library, on the processor, no video memory |
| 4 | [windows-capture](https://github.com/NiiightmareXD/windows-capture) 2.0.1 (Aug 2026) | A clean picture of the game window when something covers it | MIT | 0.2 MB, no model |

Picks 2 to 4 are NOT TESTED. For pick 2, one [user report](https://github.com/ggml-org/llama.cpp/discussions/22735) on the
smaller E2B with JSON answers measured 1.22x faster writing, and no gain at all with a q4 cache. Reading the pictures is not
sped up. The llama.cpp that LM Studio put on the MSI may be too old for it; that needs a look there.

## The trial: ViZDoom practice levels

`scripts/practice_level.py` runs the console's own AI player, Governor and motor model in an eighteen-room maze from random
starts. A pass is the game saying the armor at the far end was reached. The console never loads it and nothing in the
normal install needs it.

    python -m pip install -e ".[practice]"
    python scripts/practice_level.py --levels 40 --think 1
    python scripts/practice_level.py --levels 10 --brain model --say      (the real Gemma, on the MSI)

A stand-in brain that always knows the way at the moment of the picture answered after a set delay, so whatever failed was
the fault of what is around the model. Same 40 starts each time, 90 s of game time per level:

| Brain | Before | After |
|---|---|---|
| answers at once | 38 of 40, median 35 s | 39 of 40, median 20 s |
| 1 s to answer | 1 of 40 | 35 of 40 |
| 1 s, and 3 in 10 answers random | 3 of 40 | 31 of 40 |
| 2 s to answer | 0 of 40 | 28 of 40 |

The cause: a move carried no "let go", so the Governor kept holding it until its 500 ms watchdog. A 0.60 s walk was held
1.14 s and a 0.15 s button press 0.64 s, on every one of 60 random seeds for every move. The next picture was taken 0.3 s
after the planned end, so the model always judged a move that was still going. Now the move ends with a neutral frame, and
the next look waits until the motor model has played it out: 0.64 s and 0.14 s, and no picture is taken early.

Limits. That table is from Linux, with a stand-in for the model. A maze where left and right turn the player punishes extra
holding more than Metal Gear's fixed camera does, so expect a smaller gain there. In Metal Gear each walk now covers about
half the ground it did; `MOVES` holds may want lengthening after the first live run. NOT TESTED in a
real game.

## Gemma in the mazes, on the MSI (2026-12-30)

VERIFIED on the MSI at commit 2c499b2: Gemma 4 E4B Q4_K_M through the console's own llama-server, RTX 4060 Laptop, no game
open. Ten starts, 180 s of game time each. The first two rows ran on the MSI, the last on Linux with the same code and starts.

| Brain | Passed | Notes |
|---|---|---|
| Stand-in that knows the way, 1 s to answer | 10 of 10 | median 42 s |
| Gemma | 1 of 10 | 8 ran out of time, 1 stuck. The pass took 179 of its 180 s |
| Random moves, 1 s to answer | 0 of 10 | the same ten starts |

- 749 answers: median 0.99 s, slowest 1.46 s. The model loaded in 14 s. Peak video memory 4343 of 8188 MiB.
- Speed is not what fails: the stand-in passes every maze at the same delay. What Gemma chooses is.
- It chose forward or forward_long 576 times, a right turn 158 times and a left turn 11 times.
- 1 of 10 is too few to tell from random (its 95% interval is 2% to 40%; random moves with the code below passed 4 of 40).
- ViZDoom once failed to open its screen in the test that starts several games together, and could not be made to do it
  again. Those games shared one settings file. Each now has its own; whether that was the cause is UNVERIFIED.

One of the ten was the console's fault. In maze 2 Gemma went forward, forward_long, forward, forward_long into one wall until
the stuck limit, because only the exact move that had just changed nothing was held back. Now neither length is offered
until something changes. A test with a brain that only walks reproduces it: stuck after four of each before, turning after.
NOT TESTED with Gemma yet.

For the next run: `--say` prints what Gemma says it sees at each look, beside the steps really left, and `--pictures-first`
tries the order Google asks for (fix 2 below). Both are off by default.

## Fixes that need no new tool (found, not done)

1. Judge progress and "stuck" by the position the game reports, along `dock-trail.json`, and store that in `bot_memory`.
2. Put the pictures before the text in `llama_server.decide`. Google's [Gemma 4 guide](https://gemma.ai/get-started/best-practices/)
   asks for that order; the code sends the text first. `LlamaServer.pictures_first` can now switch it; not measured yet.
3. Take the picture off the Tk thread. `game_picture` and the run log's JPEG run inside `ai_tick`, where they hold up the
   Governor's 120 Hz. DXcam, already a dependency, can grab the same area faster than `ImageGrab`.
4. Offer diagonals. Every walking move is one of four directions.
5. Send the "before" picture at a smaller token budget (Gemma 4 takes 70 to 1120 per picture), to answer sooner.
