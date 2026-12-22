# Cradle as the AI player's brain

Cradle (BAAI-Agents, MIT, pinned at d7752fc) can pick the AI player's moves in place of the built-in model. It is off
until the player presses **AI brain: BUILT-IN** in the console, and off again at the next start.

## How it is wired

```
game picture -> AIPlayer -> cradle_brain.py ==pipe==> cradle_host.py (Cradle, own process and Python)
                   |                                      gather, find, reflect, infer, plan
                   |        <== one move name ==          (local model server, embeddings, Grounding DINO)
                   v
               Governor -> virtual pad
```

- **Moves.** Cradle's skills are the console's own moves (`ai_player.MOVES`). A skill only writes its name down. The
  console checks the name against the moves on offer and submits it to the Governor under the player's grant. Focus,
  STOP, takeback, the 10-minute grant and the stuck and loop checks are the built-in player's, unchanged.
- **Takeback.** When a grant ends, the step being worked on is dropped, the running model call is cut and Cradle's
  memory of the run is cleared. The next grant plans from the screen as it is then.
- **Keyboard and mouse.** `cradle_guard.py` runs before any Cradle code. Cradle's one input module is never loaded; the
  libraries that can send input are stand-ins; and an audit hook refuses user32, the input calls by name, new programs
  and connections that leave the PC. Cradle checks the block before it reports ready, and the console shuts it down if
  that report is missing.
- **Generated code.** Cradle can write and run its own skills. That is switched off, and so are its pickled skill files.
- **Files.** The checkout is not changed. Pictures and logs go to `%LOCALAPPDATA%\AetherGameCompanion\cradle\<time>`.

## Settings (environment variables)

| Name | Default | What it does |
| --- | --- | --- |
| `AETHER_CRADLE` | `third_party\Cradle` beside the console | the checkout |
| `AETHER_CRADLE_PYTHON` | `.venv-cradle` beside the console, or in the checkout | its Python |
| `AETHER_MODEL_SERVER` | port 11535 on this PC if it answers, else the console's own llama-server | OpenAI-format address; this PC only |
| `AETHER_MODEL_KEY` | none | key for that server, if it wants one |
| `AETHER_CRADLE_MODEL` | the loaded chat model | chat model by name |
| `AETHER_CRADLE_EMBED_SERVER`, `AETHER_CRADLE_EMBED_MODEL` | same server, else Ollama on port 11434 | embeddings; the vector size is read from the model's answer |
| `AETHER_CRADLE_DINO` | `cpu` | `cpu`, `cuda` or `off` |

With no embedding model Cradle still plays, but its skills are not ranked by the goal. With no Grounding DINO weights it
goes by what the chat model sees. Both are written to the run's `events.jsonl` (`cradle_ready`, `cradle_dino`).

## What to expect

Cradle asks the chat model three or four times for each move (up to 300 tokens each), where the built-in brain asks
once for up to 80. The game does not pause while it thinks. The time of every stage is in `cradle_step`. Not yet measured
on the MSI.

## Evidence

- VERIFIED on Linux with SYNTHETIC model answers, running the real Cradle code at d7752fc: 23 calls into its input
  functions reach stand-in keyboard and mouse libraries without the block, and 0 with it; full rounds against a local
  server; embedding sizes 384, 768 and 1024; takeback; a model server that goes away; the checkout left unwritten.
  Cradle's third-party packages (torch, OpenCV, dill, dataclass-wizard, psutil) were stand-ins in that run.
- VERIFIED on the MSI (2026-12-22): Cradle's real environment and a local model, 117 moves, median 4.0 s each. FAILED in
  the same run: Grounding DINO did not load, and one of 15 checkout tests took 3 s for a takeback where 2 is allowed. The
  finder now names what stops it, and a waiting model call looks for a cancel ten times a second. Both UNVERIFIED on the
  MSI.
- UNVERIFIED: Grounding DINO, video memory, and play in a game.

To run the checkout tests: `set AETHER_CRADLE_DIR=<checkout>`, then `python -m pytest -q tests/test_cradle_checkout.py`.
Add `AETHER_CRADLE_TEST_PYTHON=<.venv-cradle python>` to use Cradle's real packages in place of the stand-ins.

## First live run (2026-12-22, MSI) and what it showed

PARTIALLY VERIFIED: Cradle ran on the local model, about 4 s per move, and made 117 moves. The game answered to none and
stayed on its title menu. Read again from that run's log and the game's documentation:

- **Wrong button, likely.** 36 of the moves were "confirm", which pressed A. In this game's default pad order the buttons
  are first person view, weapon, punch or confirm, crouch or cancel, and A arrives as the first of them. The D-pad, which
  would have shown whether the game heard the pad at all, was pressed once.
- **One controller only, documented.** [PCGamingWiki](https://www.pcgamingwiki.com/wiki/Metal_Gear_Solid:_Integral) says
  the game selects the first controller it finds at startup. With the DualSense connected that can be the DualSense.
- **Wrong controller type, unlikely.** The search of the wrapper's list on the MSI stopped at 40 lines, just before the
  Xbox 360 entry (028E045E). A published copy of the same file has it, with the same renumbering as its neighbours. As a
  DS4 the pad's Start would arrive as the codec button, so the AI keeps the Xbox 360 kind until the check below says
  otherwise. `ai_pad.kind` in the game's profile changes it.

What changed: each game's profile may carry an `ai_pad` section (kind, buttons, one_controller), and **AI pad first** in
the console plugs the AI's pad in, neutral, before the next game starts and keeps it until that game closes. It is off by
default, because a game that takes one controller may then follow the AI's pad and not the player's.

### Check the pad first

Read only, any time: `python scripts\check_ai_pad.py --folder <the game's folder>`. Then, with the DualSense connected and
the game closed, once with `--pad x360` and once with `--pad ds4`. It prints to the terminal, writes no files, starts
nothing and saves nothing. Its RESULT says whether the game follows that pad, which button confirms, and whether the
DualSense still drives the game beside it.

| Result | What follows |
|---|---|
| The pad is followed and the DualSense too | Turn **AI pad first** on and retry Cradle |
| The pad is followed, the DualSense is not | The game takes one controller. The player chooses per start with **AI pad first** |
| D-pad moves the menu, no button confirms | Read the button table it printed and correct `ai_pad.buttons` |
| Neither pad is followed | Repeat with the DualSense off. If one is followed then, the game picks the DualSense first |

If only START confirms, the AI cannot press it: the Governor strips menu buttons from the AI's moves.

## Live check on the MSI

Needs the player at the PC for steps 4 to 6. Run it from the checkout that has `third_party\Cradle`. No installs.

1. `python -m pytest -q tests\test_cradle_guard.py tests\test_cradle_brain.py tests\test_cradle_console.py`
   Expect: all pass, none skipped.
2. Set `AETHER_CRADLE_DIR` to the checkout and `AETHER_CRADLE_TEST_PYTHON` to `.venv-cradle\Scripts\python.exe`, then
   `python -m pytest -q tests\test_cradle_checkout.py`. The input libraries are spies here, so nothing is typed.
   Expect: 15 passed. "Cradle's environment is missing X" or a `user32` refusal names a package to look at.
3. Is a model server up? `curl http://127.0.0.1:11535/v1/models`. If nothing answers, the console starts its own
   llama-server at the first handoff, so go on.
4. Open a text editor and the console. Press **AI brain: BUILT-IN**. Expect: it reads **AI brain: CRADLE**, and nothing
   starts. Open a game, hand it over (touchpad top-right, 3 s). Expect: the status line goes from CRADLE · STARTING to
   LOOKING to CHOOSING A MOVE, then AI MOVE with a move name, and the game responds to the virtual pad.
   Bring the text editor to the front while the AI has control. Expect: no text appears, the pointer does not move by itself,
   and the AI's grant ends or holds still.
5. Hand over again. While it says LOOKING, take the game back (5 s, or any stick). Expect: control returns at once, no
   move follows, and `events.jsonl` has no `intent` after the `revoke`.
6. Let it play five minutes. From `events.jsonl` record: `cradle_ready` (model, embedding size, dino, blocked),
   the median of each stage in `cradle_step`, and `cradle_dino`. Record peak video memory from `nvidia-smi`.
   Then once more with `AETHER_CRADLE_DINO=cuda` if memory allows, and once with `off`.
7. Press the button again, then close the console. Expect: no Cradle `python.exe` left in Task Manager.

It passes when 1, 2, 4, 5 and 7 hold. Step 6 is a measurement, not a gate.
