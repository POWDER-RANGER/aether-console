# Standalone GOG observation

On Windows with the workbench dependencies installed, run
.\scripts\Launch-Aether.cmd. It uses the checkout virtual environment by
default and writes launcher diagnostics under %LOCALAPPDATA%\AetherGameCompanion.
Advanced local installs can set AETHER_WORKBENCH and AETHER_PYTHON.

The **Metal Gear Solid (Standalone GOG)** card accepts the unmodified standalone
game at the standard GOG installation path. It does not use Galaxy to launch.
An already-running exact executable is selected on startup. The game stays
in its own window, and the player retains control. When the game has focus,
the console samples the verified game window. After focus loss, the console
marks the last observation as historical and does not send gameplay inputs.

MSI live smoke test of the installed observer: probable Cargo Dock spawn,
focus-loss pause, and zero intents. The observer does not certify a visit,
an elevator transition, or a playable Heliport. No model was loaded.

The scenario and mechanics material is reference only. Reported engine
timers are not calibrated wall-clock limits. Source-derived telemetry names
remain research references; the runtime observer does not read game memory.
The boss/aim/inventory policies and Dock policies have offline tests and
are not enabled by selecting the standalone profile.

Raw captures, personal paths, player logs, saves, binaries, model weights,
and private handoffs are not part of this publication.
