# Standalone MGS1 readiness check (Windows / MSI)

Run from the isolated checkout:

    .\scripts\Start-AetherStable.ps1
    .\scripts\Start-AetherStable.ps1 -StartGame -WhatIf
    .\scripts\Start-AetherStable.ps1 -StartGame -WaitSeconds 20

Without `-StartGame`, the launcher inspects the tested executable and any existing game; it never starts one. Explicit launch starts only the pinned executable if no MGS instance exists. It does not close any process, change focus, change game settings or saves, attach to the viewport, or grant bot control.

`READY_TO_LAUNCH` means installation prerequisites were found and no game was started. `WINDOW_READY` means the known PID owns the standalone foreground window and two sampled 800x600 frames demonstrated changing nonblack pixels; it does **not** certify a playable spawn, successful game input, or a full clear. Conditions such as `NO_GAME_WINDOW`, `GAME_NOT_FOREGROUND`, `BLACK_FRAME`, and `STATIC_OR_UNCONFIRMED_FRAME` are reported separately. During a live test, the route runner must still verify the scene and obtain a normal Governor delegation before input.

Only metadata goes to stdout and the local JSONL log at `%LOCALAPPDATA%\Aether\logs\stable-launch.jsonl`; no frames or credentials are stored. Exit code 0 indicates a reported readiness state and 2 a refusal or observed blocker. If an existing game conflicts or is not responding, this tool leaves it alone.

## Stock GOG baseline

Use `-Profile GogStock` for the original Program Files installation. It reports STOCK_VIDEO_READY only for exact foreground game pixels, not for bot readiness, and does not apply the 800x600 route profile. Add `-StartGame` only to start a missing game. No process is stopped by the launcher. Install path, executable hash and Windows session must match.


## MSI baseline evidence

The stock GOG copy advanced through its title demo at 1920x1080. A single focus-gated Space pulse sent through a signed Governor packet changed the displayed game state to the title menu; the output returned to neutral. This verifies stock menu input only, not the 800x600 bot route or embedding. The [original PC manual](https://manualmachine.com/gamespc/metalgearsolid/1119516-user-manual/) identifies Space as the default title-demo menu action. A preceding Enter pulse did not demonstrate a visible transition.


## Verified stock gameplay input

A fresh Normal game reached the Cargo Dock. The visible stock 1920x1080 client was cropped to its 4:3 content and normalized to 800x600; three consecutive observations passed the Dock spawn check. A single 360 ms focus-gated left pulse through the signed Governor adapter moved Snake left of his original floor landmark. Before/after frames show the avatar displacement, not merely moving credits or radar. All keys were released and no continuous bot was left running. This is a stock-display smoke test, not an embedded or full-route run.

Local validation used an intent log and before/after gameplay frames. Raw local artifacts are not included in this repository. No game binaries, save files, or model state were edited.
