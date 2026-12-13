# Æther and Powder Ranger Bot | game-agnostic engineering handoff

December 8, 2026 (Iowa time). Review snapshot, not a release.

## Renderings

![Figure A. Title-neutral dashboard concept.](renderings/dashboard.jpg)

![Figure B. PR layouts and equivalent example inputs.](renderings/controllers.jpg)

![Figure C. Æther desktop icon.](renderings/icon.png)

![Figure D. Transparent artwork actually wired into the DualSense layout.](renderings/overlay.png)

## Reviewer brief

Review Æther as a game-agnostic Windows play workspace for Powder Ranger Bot. Æther hosts a live game surface, displays what the companion is doing, and gives the player control of handoff, advice and STOP. The Powder Ranger Controller is a logical controller; the outline uses the player's physical layout and a PR center mark, and the game-facing adapter is separate. Do not interpret the UI shape as evidence that Windows created that exact controller type.

Please look hardest at lifecycle, input focus, authority transitions, and game-profile boundaries. This is a source and evidence review, not an installer or a release. No individual titles, title profiles, walkthroughs, screenshots, game binaries, save data, proprietary assets, credentials, raw controller traces, or platform account exports are supplied. The included rendering of the play area is an original anonymous test scene.

## Latest owner requirements

The console opens to a navigable Game Library, not to one hardcoded title. Use scrollable storefront shelves for installed local games. Launch is explicit after selection, and the selected profile—not the shell—owns executable metadata, launcher handoff and optional companion hints. Use one game process and one visible workbench play surface. Avoid showing a laggy duplicate mirror. Support existing launchers without replacing their login and update responsibilities.

Game view dominates. Keep the translucent PR controller near the HUD, with independent copper highlights for actual sticks, buttons, bumpers and triggers. The lower companion strip shows presence and the current authority separately, has a visible STOP, and lets Enter send text. A highlighted button also supports Enter, including numpad Enter. Do not expose engineering one-step probes in the normal play UI. Keep Guide, Demonstration, and Coaching conceptually distinct: advice without taking the pad, fully automated demonstration, and self-paced pause/replay practice. Those modes are not all complete.

On the physical DualSense, touchpad click held 3 seconds takes control from an assigned companion, and 5 seconds hands it back from the player. A release and new press are required; an uninterrupted long press cannot reverse the first handoff. PS held 3 seconds opens Ask without handing back. STOP stays separate and immediate. Leave personal mappings and existing saves alone. The owner specifically deferred work on new online/offline gating; keep this phase focused on basic window and input interoperability. Existing STOP and focus protections remain.

## Current architecture

Shell and catalog. The Windows Tk workbench starts at an installed-game library. Scrollbar, mouse wheel and tab navigation reach separate shelves. Profile data provides a local executable or a storefront launch reference; the shared workbench remains title-independent. If a previously selected game is running, it uses that verified window rather than knowingly creating a duplicate. Storefront launch can be handed to its supported application; that does not imply the storefront title will embed or that the shell can authenticate or install it. This version has a small profile list, not exhaustive installed-library discovery.

Viewport. The first prototypes used a screenshot mirror and then positioned a separate native top-level window. Both were superseded. The current version embeds the verified Win32 window as a child of the Æther viewport using its original renderer, saves/restores the prior style and bounds, and does not inject code into the game. The shell and hosted executable are still different processes. A capture replacement, window parenting, and a virtual machine are three separate techniques; no guest is required to embed an ordinary compatible Win32 window.

Input and authority. The Governor alone applies game output. The prototype has an existing game-facing X360-style adapter, an optional DS4 transport, and a keyboard diagnostic path. These are adapters, not PR branding, and none is yet qualified for generalized play. The controller overlay observes only frames successfully submitted to the adapter and clears on neutral. Physical HID gesture handling is separate from virtual output; the physical controller does not get identified by reading back the bot's virtual device. Lay out an explicit model if recognized, otherwise use a neutral outline rather than claim an exact physical shape. Routed output and in-game acknowledgement are different forms of evidence.

Companion intelligence. The composer currently answers a small set of local questions and can remain available while the player owns the controls. A per-game pack is the intended place for controls, observable state cues and optional tips; none of that title-specific content is included here. No verified route autonomously interprets a new scene today. A Windows dictation path can fill the composer, but controller-triggered microphone/transcription, typed directive execution and coaching playback are not implemented end to end.

## Evidence and open problems

Verified on the MSI:
- Native child hosting passed a cross-process test window: actual parenting, expected bounds, fail-closed default focus and restoration to a standalone window. One real installed application later logged native embedding. The former screenshot loop was removed from the play view; no desktop-versus-embedded input-to-display benchmark was run.
- Windows recognized the user's physical DualSense in the presence of a virtual output adapter. A bounded check received 547 valid physical HID reports. The attended trial logged completed handback and takeover gestures; the user independently saw the countdown, Companion ready/neutral, and Player driving. Actual PS-button composer opening was covered by fixtures, not independently witnessed on hardware.
- Latest local run: 120 governor/pad tests passed. Independent workbench fixture assertions passed for generic library startup, two installed storefront shelf examples, focused Enter and numpad Enter, disabled buttons, mocked routing, actual artwork load, independent trigger/bumper glow, neutral clearing, and clean shutdown. These are fixture results. No Linux gate or hosted CI was run on the local workbench edits. Nothing was pushed.

Still open:
- A real game did not reliably accept bot keyboard output. One attempt was rejected for focus; a subsequent retry registered zero sampled movement keys. No live bot-controlled movement or mission completion has been verified. Do not interpret controller device creation, OS readback, or a glowing overlay as a game response.
- The user reported mouse reachability problems and focused Enter appeared inert in the prior UI. The Enter binding was missing, and the console could be too tall for the work area. The code now binds both Enter keys, sizes to the work area, and declares whether it launches or attaches. The user’s actual mouse access to STOP and composer has not been re-tested after this fix. A sampled system cursor rectangle was not confined at the time of one check; clip/capture is a hypothesis, not an established cause.
- New artwork is more faithful to the agreed direction and has dynamically aligned highlights. Figure A is a neutral UI concept, not a pixel-perfect screenshot of current UI. Figure B compares design layouts; Figure C is the icon; Figure D is the transparent asset wired to the current DualSense renderer. The user has not yet reviewed the updated art inside a real live viewport.
- Library: service can detect the initial local installs and map the configured shelves. The latest shelf/launch path was exercised with a fixture and mocks, not a fresh live end-to-end launch. Need broad discovery, per-store errors/ownership handling, safe attach/detach transitions, and behavior for unembeddable or fullscreen-only targets.
- Need actual player-playable handoff, autonomous perception/control, fresh neutral evidence on interruption, matched controller display for unsupported models, speech directives, contextual tips, and replay/coaching implementation.

## Source and restart map

MSI working tree: %USERPROFILE%\Aether\game-workbench, inherited base 5752dbc. The added workbench files are local and untracked; the archive contains a deliberately title-free review snapshot, not the MSI library configuration. Desktop shortcut: Æther Game Companion. Launcher lives at %LOCALAPPDATA%\AetherGameCompanion\Launch-Aether.cmd. The latest edits load on the next ordinary console start; I did not restart the user's live session for this handoff.

Source bundle map:
- scripts/ranger_console.py (renamed scripts/aether_console.py on 2026-12-13; the old name still starts it): workbench UI, scrollable library, generic launch lifecycle, composer, physical holds and output wiring.
- scripts/game_catalog.py and installed-game-profiles.json: loader and nonlaunchable example profiles. The actual title profiles and hints were deliberately omitted.
- scripts/native_view.py: native child hosting, focus verification and restore.
- scripts/controller_profiles.py, controller_overlay.py, dualsense-pr-outline.png: hardware-family selection, PR art, and emitted-frame rendering.
- scripts/raw_pad.py and pad_gestures.py: HID source filtering, report validation, fresh hold timing and release rules.
- src/aether/control and tests/control: owner-controlled shared governor dependencies and coverage. tests/test_workbench_pad_gestures.py covers protocol/button holds. README-REVIEW.txt provides a review command. Source fixture requires Windows for UI/RID; pure intent logic is portable.

Repository reference for the reviewer: https://github.com/POWDER-RANGER/aether-platform. The review snapshot is neither current remote main nor an upstream-ready release. Preserve the owner's requirement to run relevant Linux checks before any future push. No push is requested by this handoff.

## What to ask the other agent

1. Review safety/correctness of HWND parenting, exact process/window ownership, DPI, restore, background focus, and controller-overlay hit testing. Demonstrate with a synthetic test app before trying an installed title. Make STOP usable even if the child captures focus; verify the mouse and keyboard paths rather than just checking that callbacks exist.
2. Hardening: prove a complete, bounded adapter-output-to-observed-movement loop under foreground verification, including neutral on release, focus loss, STOP and disconnect. Identify the smallest game-agnostic receiver fixture first. Without an observed live response, report transport validation, not autonomous play.
3. Review the catalog boundary: generic controller/launcher capability declarations, profile validation, locale-safe executable identity, duplicate behavior, and honest unsupported states. Find where a selected-title detail can leak into the shell. Expand with fixture profiles first.
4. Compare the approved controller visual to the source renderer at 100% and scaled DPI. Review whether one coherent state indicator is enough to communicate who can drive; distinguish showing an active companion from the companion currently sending controls.
5. Design proof for a bounded demonstration: verified start, confirmed visible objective, no manual intervention, no new input after STOP. Preserve source and test evidence without collecting gameplay recordings. Audit exactly what was tested vs. what remains a design idea.

Technical references: Microsoft Win32 window parenting https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setparent ; Windows Raw Input https://learn.microsoft.com/en-us/windows/win32/inputdev/about-raw-input ; Epic launcher protocol https://dev.epicgames.com/docs/epic-games-store/protocol-activation .
