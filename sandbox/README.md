# PR-REX Build Sandbox

This folder is the builder's map for safe, repeatable development. It is not a VM, a game copy, or a second runtime. Product code stays in `src/`, `scripts/`, `agent-eval/`, and `game-packs/`; the sandbox explains how to add contracts, synthetic fixtures, and research without mixing them with live play.

## Current source snapshot

- Upstream draft source: `POWDER-RANGER/aether-console`, branch `claude/project-thread-vsk6lh`, commit `c36f65c`.
- Isolated local feature branch: `codex/aether-companion-first-milestone`.
- The local worktree has uncommitted edits in `scripts/ranger_console.py`, `agent-eval/live/botlink.py`, and `agent-eval/live/agent_runner.py`. Review `git diff` before building on them.
- The installed desktop shortcut uses a separate, user-modified workbench. Do not copy over it or treat it as this sandbox.

## Map

| Location | Put here |
| --- | --- |
| `contracts/` | Shared data and boundary contracts for observations, proposals, packs, and run records. |
| `fixtures/` | Deterministic synthetic scenes and receiver fixtures only. Label every synthetic artifact. |
| `research/` | Source index, claim summaries, provenance, confidence, and unresolved contradictions. |
| `src/aether/sim/` | Existing synthetic-only simulation primitives. Keep fixture implementations here or in tests; do not create a second simulator. |
| `game-packs/` | Versioned per-game knowledge and perception data. Do not move title knowledge into the console shell. |
| `evidence/` | Immutable criterion/run evidence, following `AGENTS.md`. Keep personal captures and downloaded media outside the repository. |

## Reproduce the development environment

From the repository root in PowerShell, run the setup/build script:

```powershell
PowerShell -ExecutionPolicy Bypass -File .\sandbox\Build-Sandbox.ps1
```

It creates `.venv` from an installed Python 3.11 executable discovered through `py -0p`, installs the pinned development and Windows dependency sets, then builds the repository as an editable package. To run the separate checks:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\ruff.exe format --check .
```

The local `.venv` was created with CPython 3.11.16, the pinned development lock, and the Windows extras. The Windows lock records versions resolved for this sandbox; it does not qualify the hardware driver or game output. Test and lint commands above are handoff commands, not results from this session. Read `AGENTS.md`, `docs/handoff/HANDOFF.md`, `engineering/STATUS.md`, and `engineering/RND_PLAN.md` before changing runtime behavior. Live game sessions remain owner-attended and bounded by the plan.

## Hard boundaries

- The Governor remains the only controller-output authority. The player owns input at startup; takeover and STOP must neutralize output.
- Decisions use on-screen observations. Unknown or unmeasured facts never authorize an action.
- Keep intended, accepted, delivered, and observed actions as separate evidence fields.
- Do not commit commercial game binaries, proprietary frames, personal recordings, save data, secrets, or model weights.
- Do not claim a game works because a fixture, model, virtual device, overlay, or route counter worked.

Builder handoff: [`../docs/handoff/AAA-BUILD-HANDOFF.md`](../docs/handoff/AAA-BUILD-HANDOFF.md).
