# MGS1 combat policy, first integration slice

Target: original GOG PC build, Ocelot visit v011 and Psycho Mantis visit v028.
This worktree implements a replay/fixture path, not a deployed combat driver.

## Data and execution separation

1. CombatPerception reads configured pixel regions at the pinned resolution.
   BarReader, aligned icon templates, optional OCR count parsing, and color-blob
   observations all carry source, frame identity, and timestamp. An ambiguous
   match, black frame without the HIDEO glyph, OCR miss, or stale observation
   does not imply a negative fact. Thermal/visual centroids are candidates only;
   they do not confer target identity or clear line of sight.
2. BossPolicy selects a semantic phase or one demand. InventoryPolicy latches
   an equip transaction, checks the observed tray/cursor, caps steps and elapsed
   time, releases the tray, and confirms the HUD on distinct frames.
   CombatAimPolicy proposes directional corrections or one ammo-gated fire
   pulse only when aim and the line to an unprotected target are verified.
3. CombatSession accepts a configured boss and current adapter, then translates
   eligible proposals into bounded semantic GamepadFrames with a final neutral
   frame. The signed wire message uses the existing Governor protocol and a
   caller-supplied player delegation. It cannot mint a delegation, open an
   input device, switch adapters, or send to an application by itself.
4. The Governor remains the actuator owner. Synthetic integration tests run
   the actual signed packet through the actual Governor and its DryRunAdapter.
   No live output is hooked to the installed workbench.

## Evidence requirements before trying either fight on MSI

- Pin 800x600 build/profile and load owned local captures for life bars,
  boss HUD, equipped item/weapon labels, menu states and count crops.
- Use exact arena and active boss evidence. Ocelot additionally needs same-space
  radar positions, measured D-pad travel bounds, the closed Baker/C4 fence,
  affirmative clear-path/shot evidence, and measured reload cues.
- Mantis requires the active keyboard adapter (never switches it autonomously),
  real HIDEO positive and active-arena negative samples, Meryl state, furniture
  volley cues, and a separately verified nonlethal binding if enabled.
- Capture an independent story cue alongside sustained boss HUD absence.
  Blackout, missing ROI pixels, repeated snapshots, and empty ammo are not wins.
- Confirm semantic weapon/shoulder bindings, observe release-to-neutral and tray
  hold behavior, and replay the full encounter before authorizing live output.
  Quick reload remains a proposal with no generated button sequence. The generic
  scope skill is implemented but neither of these two encounters uses it.
- Keep game saves, binaries, process memory, controller drivers and installed
  app unchanged. No performance or full-game completion claim follows from this
  work. NitroGen and Pixel2Play remain optional bounded proposal sources, never
  observed facts that authorize firing.
