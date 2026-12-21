# Æther / PR-REX — AAA Build Handoff

**Purpose:** let the next builder continue the accessibility-first game companion from a reproducible, evidence-led sandbox. “AAA” here means dependable player-facing quality and disciplined engineering, not a promise that one model already masters every game.

## Product target

Æther is the player’s local play workspace. PR-REX is a player-directed companion that can coach, assist with bounded play, and eventually take on larger tasks when the player delegates them. The player can reclaim control at any time. The companion observes the visible game, uses a virtual controller through the Governor, checks what happened, and explains uncertainty plainly.

Support multiple genres through a shared runtime and independently validated Game Packs. Do not claim universal play: every game/build needs its own controls, perceptual facts, objectives, and evidence.

## Architecture and ownership

```text
Game window -> capture -> perception/belief -> directive + policy -> action proposal
                                                               -> Governor -> virtual pad -> game
Player <-> Æther Console <---------------- status / evidence <-------------------┘
```

- **Console:** library, game window, player/companion authority, composer, controller display, and STOP. It never owns game-specific routes.
- **PR-REX runtime:** directive interpretation, observations, world belief, planning, coaching, and learning. Language models may interpret goals and resolve ambiguity; they do not emit raw controller output.
- **Game Pack:** versioned game/build profile, bindings, objectives, visual recognizers, routes, recovery, tips, evidence sources, and confidence.
- **Governor:** sole writer to the virtual controller. Reject stale or invalid intents, prioritize takeover and STOP, and neutralize on fault or focus loss.
- **Learning:** append-only experience records; label outcomes between sessions; compare against held-out attempts; promote only with a rollback path. Never make uncontrolled online self-modification part of live play.

Use three clearly distinct player experiences: **Guide** gives advice without driving; **Coaching** supports player-paced practice and replay; **Delegation** drives only within a bounded player-approved task. Show only a mode whose behavior is actually implemented. Online speech or chat should be player-authorized, with outgoing messages shown for approval.

## Build quality bar

1. **Accessible by default:** keyboard and controller reach every player action; focus is visible; targets meet the design system’s 44px minimum and STOP is at least 56px. Takeover and STOP stay visible while a game is hosted.
2. **Truthful state:** distinguish companion presence, authority, operational state, evidence status, and game output. Keep proposed, accepted, delivered, and observed actions separate.
3. **Bounded behavior:** every action has preconditions, a limit, an expected screen result, and abort conditions. Uncertain critical facts hand control back; timers never certify progress.
4. **Reproducible development:** pinned environment, synthetic fixtures, explicit run IDs, preserved failures, and platform-specific verification. Never turn synthetic success into a gameplay claim.
5. **Local-first play:** the real-time path must keep working without a hosted language model. Slower planning assists only when needed.

## Source map

- `scripts/ranger_console.py`: Windows console, game library, viewport, authority controls, and composer.
- `src/aether/control/`: protected Governor/control boundary; do not edit without explicit owner authorization.
- `src/aether/capture/`, `src/aether/perception/`, `src/prrex/`: capture, perception, and companion scaffolds.
- `agent-eval/live/`: experimental evaluation and runners; inspect control path and evidence status before reuse.
- `game-packs/`: game-specific data, kept out of the shell.
- `src/aether/sim/`, `sandbox/fixtures/`: synthetic-only support.
- `engineering/RND_PLAN.md`, `engineering/STATUS.md`, `engineering/BACKLOG.md`: current work order, evidence, and open work.

## Ordered work

1. Review the current branch diff and make the console’s control/output status truthful and accessible. Do not install it over the owner’s separate workbench.
2. Measure existing screen recognizers against the public-source labels described in `engineering/RND_PLAN.md`. Add only the missing recognizers needed by the first checkpoint. A gate may use a fact only after it meets its measured bar.
3. Migrate the live runner to screen-only decisions and virtual-controller intents through the Governor. Remove timer-based progress. Keep the scripted policy, frozen comparison policy, and learner separate.
4. Prove the first owner-selected game checkpoint from a verified start, with on-screen confirmation at every step and a visible recording of success. Use the attempt/time limits in the R&D plan; repeated same-cause failure ends that session.
5. Freeze the first successful baseline, then import a second game through a Game Pack without changing the console shell. Expand titles one verified pack at a time.

The detailed title-specific sequence and current blockers are in `engineering/RND_PLAN.md`; do not restate or silently reorder it here.

## Latest console pass — source changes, not hardware verified

- The console now sizes itself to the Windows work area. Both embedded and docked game windows are resized to the largest fit that preserves the game's detected aspect ratio.
- A DualSense input path now decodes full USB and Bluetooth HID reports, maps buttons and sticks into Æther's canonical `GamepadFrame`, and sends `Source.PLAYER` intents through the existing console Governor. The player must select **Take Control** and the game must have focus. Bluetooth pairing remains a Windows setting.
- **Controller Map** shows the actual fixed DualSense-to-virtual-pad mapping. Per-game remapping, calibration, Xbox wireless input, and Bluetooth hardware verification are still open.
- The bot was not upgraded in this pass. The console remains Guide Only; game/genre bot-team dropdowns and a validated autonomous driver are not implemented.
- The cursor/z-order issue remains undiagnosed. The small controller overlay deliberately passes pointer events through to the game; that explains click-through over the overlay, but it does not establish the reported cursor-under-console cause.
- Do not mark the wireless bridge or viewport resize **VERIFIED** until checked on the MSI with the paired controller and an attended window-resize/focus pass.

## Resume this sandbox

The source was fetched from `POWDER-RANGER/aether-console`; remote draft branch `claude/project-thread-vsk6lh` and the local base both resolve to `c36f65c`. The active local branch is `codex/aether-companion-first-milestone`. Its local CPython 3.11.16 `.venv` has the pinned development packages and Windows extras installed. The worktree has uncommitted source and handoff changes; start with:

```powershell
git status --short
git diff
```

The repeatable setup and sandbox boundaries are in [`sandbox/README.md`](../../sandbox/README.md). No test result is claimed, and no PR was pushed or merged. In a previous UI session, a mis-targeted accessibility click accidentally opened a game; the owner stopped further computer control. Its present state is unknown. This console pass changed source only and did not control the game.
