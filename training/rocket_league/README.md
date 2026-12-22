# Rocket League bot training

Train a bot in simulation on a rubric you write, watch it from above, then play it offline.

**Status, 22 December 2026: the learning step is not in yet.** Everything around it is built and tested on
Linux: arena, matches, rewards, field view, scoring, checkpoints, limits, and the RLBot v5 export. No bot has been
trained. Nothing here has run on Windows, on a graphics card, or inside the game.

**Offline only.** The bot plays in the simulator and in offline matches that RLBot starts. It never goes into online
matches or private online lobbies, and nothing here hides that a bot is playing.

## The parts

| You want to | Look at |
| --- | --- |
| Change what it is paid for | `rewards.toml`: a weight and a reason on each line |
| Write a new reward | `rltrain/rewards.py`: one short function each |
| Change network size, workers, limits | `config.toml` |
| See what it does on the field | `python -m rltrain watch` |

A mistake in either file stops with the name of the line, before anything runs.

## Commands

Run them in this folder with the environment's Python (`.venv\Scripts\python` on Windows, `.venv/bin/python` on Linux).

```
python -m rltrain doctor                                 is this machine ready?
python -m rltrain speed                                  how fast do the simulators play here?
python -m rltrain watch --name untrained --stage play    the field from above, no bot needed yet
python -m rltrain score --name untrained                 touches per match before any lesson
python -m rltrain score --name ranger                    the trained bot beside the untrained one
python -m rltrain stop --name ranger                     ask a run to save and stop
python -m rltrain export --name ranger --to exports/r1   write the bot for RLBot v5
```

`start` and `resume` arrive with the learning step. The limits they obey are already in `config.toml`: hours,
dollars and the size of saved checkpoints. A checkpoint is one file, `checkpoints/<bot>/<steps>.pt`. Copy it to
another machine and it carries on there. It holds numbers only, so opening one cannot run code.

## Measured so far

On this session's Linux machine, 4 virtual cores at 2.1 GHz, no graphics card:

| What | Result |
| --- | --- |
| Simulation, one against one, 3 or 4 simulators | about 14,400 decisions a second |
| Simulation, one simulator alone | about 7,000 decisions a second |
| Memory per simulator, 8 matches each | about 33 MB |
| Untrained bot, lesson `touch`, 200 matches of 10 seconds | 0.09 ± 0.06 touches a match; 5% of matches had one |

The last row is the "before". Training counts as working when the same 200 starts give clearly more.

## Set up the MSI

One pass, about 10 GB of free disk to be safe. The Linux environment took 5.3 GB; the Windows size is not measured.

1. Python 3.12. The MSI has 3.14, and RLGym needs a numpy that has no ready-made package for
   it. `py install 3.12` puts 3.12 beside it and changes nothing else.
2. In this folder: `powershell -ExecutionPolicy Bypass -File setup.ps1`. It makes `.venv` here, installs PyTorch for
   CUDA 12.6, RocketSim, RLGym and RLBot's Python side, then runs the check and the tests.
3. Expect `doctor` to name the RTX 4060 and its free memory, and every test to pass except one that is skipped on
   Windows.
4. `python -m rltrain speed`. Write the number down: it decides whether renting anything is worth it.
5. `python -m rltrain watch --name untrained --stage play` opens the field window. Escape closes it.

`gpu_memory_gb` in `config.toml` will cap what training takes, so the local models keep the rest of the 8 GB. It takes
effect with the learning step, like the other learning settings there.

On Linux, at home or rented: `./setup.sh`, or `./setup.sh cpu` without an NVIDIA card.

## Your own arena files

The simulator needs the shape of the arena. By default it uses one built in `rltrain/arena.py` from published
measurements: right size, goals, corners and wall feet, but flat corners and square nets. The real shape is better for
wall play and for the last bit of accuracy.

To use the real one, extract it from your own copy of the game with VirxEC's RLArenaCollisionDumper (MIT, Windows and
Linux; last updated January 2024). With the game closed, it reads `TAGame\CookedPCConsole` and needs the `umodel`
program beside it. Put the result in `collision_meshes\soccar\*.cmf` here and set
`arena = "collision_meshes"` under `[train]`. Not tried yet. Git ignores those files. Never commit them.

The `rlgym` package installs a set of arena files with itself. This code starts the simulator on its own arena first,
so that set is not loaded, and a test checks it.

## Playing the finished bot offline

`export` writes `bot.py`, `policy.npz`, `bot.toml` and `match.toml` (you against the bot, one against one, launcher
set to Epic). RLBot v5's server reads `match.toml`, starts the game in its bot mode and runs `bot.py`. A test checks
that RLBot's own loader accepts both files, and that the bot sees the same numbers from an RLBot packet as it saw in
the simulator. It has not driven a car in the game.

For the console: the Rocket League work in draft PR 7 already covers launching and the offline lock. It would only
need to hand RLBot the exported `match.toml`. The car is driven by RLBot, so the bot needs no virtual pad.

## Why these projects

| Project | Checked 22 December 2026 | Choice |
| --- | --- | --- |
| RocketSim 2.2.1 | Released April 2026, MIT, Windows package | Used |
| RLGym 2.0.1 | April 2025, Apache 2.0, Python only | Used |
| rlgym-learn 2.0.0 with rlgym-learn-algos 0.4.2 | August and September 2026, Apache 2.0, Windows packages | Tried, not used: see below |
| rlgym-ppo | Apache 2.0, not on PyPI, used in RLGym's own tutorial | Not used: older, one match per process |
| GigaLearnCPP | C++, no installation guide, license not stated on the page read | Later, for speed |
| rlgym-compat 2.3.6 with rlbot 2.0.0b58 | July 2026, Apache 2.0; RLBot's v5 line is still a beta | Used for playing |
| Rlgym-v2-to-rlbot-v5 | MIT, last change March 2025, an example you edit by hand | rlgym-compat does this now |

rlgym-learn was the first choice and stalled here within seconds. Its source shows why. After it tells a simulator to
go, it empties that simulator's mailbox. A fast simulator has already answered by then, the answer is thrown away, and
both sides wait five seconds (`send_env_actions` in `env_process_interface.rs`). It also reads shared match numbers
from the wrong place at start-up and crashes. Release 1.0.4 does not have the first fault. A short trainer that plays
many matches per process fits this folder better, and is easier to read and change.

## Where to train

Nothing was rented for this. Simulation speed on rented machines is worked out from the 3,600 decisions a second that
each virtual core managed here, so treat it as a guess until `speed` runs there. It is also a ceiling, because
learning takes time too.

| Machine | Price an hour | Simulation, estimated | Decisions per dollar | Notes |
| --- | --- | --- | --- | --- |
| MSI, RTX 4060 | electricity | not measured | no rent | Run `speed` first |
| E2B, 8 virtual cores, 8 GB | $0.53 | 29,000 a second | about 195 million | No graphics card. One hour per session on the free plan |
| Google g2-standard-8, L4 card, spot | $0.51 | 29,000 a second | about 200 million | Can be taken away at any moment |
| Google g2-standard-8, L4 card | $0.85 | 29,000 a second | about 120 million | Not on a free-trial account until it is upgraded |
| Google g2-standard-32, L4 card | $1.73 | 115,000 a second | about 240 million | Same condition |

**Use the MSI first.** With this trainer the processor plays the matches, so a rented card with 8 cores mostly buys
the same 8 cores. $100 there is roughly 187 hours, or 19 billion decisions at best, in sessions of an hour.

**The bigger jump is a simulator that runs on the graphics card.** Two projects do that, both for non-commercial use
only. GigaLearnGPU reports 160,000 to 200,000 steps a second, learning included, on an RTX 3070 under Windows.
NitroLearn reports 140,000 to 394,000 depending on network size, without naming its card. Neither was tried here, and
no source was found for an RTX 4060. If the MSI turns out slow, test one of those before renting.

### Before anything is rented

Two stops, because Google bills the card on file once credits run out, and a program cannot stop a machine that has
hung:

1. In `config.toml`: `max_hours`, `price_per_hour` and `max_dollars`. The run saves and stops itself, and dollars add
   up across every resume.
2. On the machine: E2B ends a session at its time limit. On Google, create it with
   `--max-run-duration=3h --instance-termination-action=DELETE`, and copy the newest checkpoint off before then. A
   stopped machine still pays for its disk.

Renting, signing in and spending credits wait for the owner to name the machine and the most it may cost.

Sources: e2b.dev/pricing (21 December 2026); Google Cloud accelerator-optimized prices for Iowa (copy from September
2026) and its free-trial page (21 December 2026); the GigaLearnGPU and NitroLearn pages on GitHub (November 2026).
