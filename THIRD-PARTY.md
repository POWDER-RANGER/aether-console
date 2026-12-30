# Third-party components and licenses

Æther's own code and documents are under the MIT license (`LICENSE`). The components below keep their own licenses. None of them is copied into this repository unless the table says so.

| Component | License | In this repository | How Æther uses it |
| --- | --- | --- | --- |
| RLBot v5 (server, clients and bot pack) | MIT for the server and clients; the server includes a closed-source library, `Bridge.dll`; bots in the pack have their own licenses | **No.** Optional; the player installs it | The console reads match data from its local server in offline matches |
| `rlbot_flatbuffers` 0.19.0 | MIT | **No.** Optional; not in the lock file | Decodes that server's messages |
| Big Shoulders Display (subset) | SIL Open Font License 1.1 | Yes: `interfaces/shared/design/fonts/` with `OFL.txt` | Display typeface |
| NitroGen (code and model weights) | NVIDIA License: **non-commercial research use only**; excludes military, surveillance, nuclear and biometric purposes | **No.** Installed separately; weights are never committed | A separate server process PR-REX talks to over a local socket. Anyone running PR-REX with NitroGen is bound by NitroGen's license, so that configuration is research-only |
| Cradle (BAAI-Agents, commit d7752fc) | MIT, Copyright (c) 2024 BAAI-Agents | **No.** Installed separately in `third_party/Cradle` | Optional brain for the AI player, in its own process and Python environment. The console replaces parts of it in memory (`scripts/cradle_host.py`) and never changes its files. Off until the player turns it on |
| GroundingDINO (SwinB weights) | Apache-2.0 | **No.** Installed separately with Cradle | Finds the thing Cradle names on the screen |
| OpenSpeedy | GPL-3.0 | **No.** Not installed yet; it waits for the owner's go. Its command names were read from its source, no code is copied | A separate program that would speed up the offline VR training program during practice (`training/mgs_vr/README.md`). Never while a game with an anti-cheat runs |
| RocketSim, RLGym, rlgym-compat, RLBot's Python interface, PyTorch | MIT; Apache 2.0; Apache 2.0; MIT; BSD-3-Clause with parts under Apache 2.0, MIT and BSL-1.0 | No. Installed into `training/rocket_league/.venv` only | Simulation, training and offline play of a Rocket League bot. Arena files from the game are never committed |
| ViZDoom (with Freedoom's art and levels) | MIT for ViZDoom's own code; the ZDoom engine and Freedoom carry their own licenses | **No.** Optional install (`pip install -e ".[practice]"`) | Practice levels for the AI player, `scripts/practice_level.py`. The console never loads it |

The MIT license covers only the code written for Æther. It does not relax any third-party license. A backend added later is listed here with its license before it is used.
