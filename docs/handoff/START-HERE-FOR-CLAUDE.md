# START HERE: Æther independent review and MSI access runbook

**Tell the reviewer:** Read this file first. Execute the level of review your tools actually support, then follow the ten review tasks below. Audit the snapshot, not the mockup. Do not imply that a console, bot, controller or game was tested unless you personally observed that evidence or cite it as prior evidence.

## 1. How to get the files

- Curtis: Download the **v2 review ZIP** from the conversation it was sent in and transfer that ZIP yourself. This is the private transfer point, not a message sent to the reviewer and not a public repository. For a review session that cannot open ZIPs, extract locally and upload this file, HANDOFF.md, the four files in renderings/, and the requested source files individually. For a session with no uploads, paste this file and HANDOFF.md, then provide the relevant source excerpts on request.
- In the ZIP: START-HERE-FOR-CLAUDE.md is this runbook; HANDOFF.md records product decisions and prior evidence; renderings/ contains neutral or original visuals; source/ is the audited source snapshot. Its catalog entries cannot launch a commercial title. No external repository or storefront access is needed.
- The live MSI checkout has local changes. Do not substitute a GitHub clone for this snapshot or presume remote main contains the current workbench.

## 2. Pick the right access level

| Level | What the reviewer can use | What it can conclude |
| --- | --- | --- |
| Attachment-only chat | Uploaded snapshot and original renderings; no shell, accounts, display, or device | Static findings, hypotheses and test plans only |
| Cloud shell, or MSI shell without an interactive Windows desktop | A folder containing the snapshot plus Python, package tooling and pytest | Portable tests and source audit; no live focus, hardware, or latency claims |
| Local agent CLI on the MSI in Curtis's unlocked desktop session | The scoped review folder, PowerShell, existing Python, and a synthetic receiver; Curtis attends any GUI or physical controller tests | Native Windows fixture evidence, plus physical evidence only for actions Curtis actually performs |

The other assistant’s connection and permissions do not carry over. Do not transfer tokens, remote desktop credentials, MCP config, SSH keys, browser sessions, storefront data or the NSI environment. This review does not need any bridge, tunnel, admin access, background service, or agent access to the live desktop. Do not disable approval prompts. A working directory is a scope convention, not a security sandbox. If stricter isolation is needed, use attachment-only review or a separate non-admin Windows account with only the staged folder available. Do not widen access to fix a missing capability.

## 3. Start on MSI: Curtis runs this once

Download the ZIP to Downloads, then use **non-admin PowerShell on the MSI**. The folder name is unique, so this does not overwrite prior work.

~~~powershell
$zip = Join-Path $HOME 'Downloads\Aether-Game-Agnostic-Review-Packet-v2.zip'
if (-not (Test-Path -LiteralPath $zip)) { throw 'Download the v2 review ZIP first.' }
$review = Join-Path $HOME ('Aether-Review-' + [guid]::NewGuid().ToString('N').Substring(0,8))
Expand-Archive -LiteralPath $zip -DestinationPath $review
Set-Location -LiteralPath $review
Get-FileHash -LiteralPath $zip -Algorithm SHA256
claude --version
claude --permission-mode plan
~~~

Tell it: “Read START-HERE-FOR-CLAUDE.md. Audit this staged copy. Give me your test plan first, then show me the exact commands you want me to approve. Write results in this staged folder only.”

The agent CLI was detected on the MSI as version 2.1.317. Its sign-in and permissions were not tested. Curtis handles any login. For execution, leave plan mode only when Curtis approves the commands; use prompts rather than bypass mode. Refer to [agent CLI setup](https://code.claude.com/docs/en/overview) and [permission modes](https://code.claude.com/docs/en/how-claude-code-works) if the local installation behaves differently. If GUI tools are unavailable, Curtis operates the fixture and reports the observations; don't turn that into a reason to grant unattended desktop access.

## 4. Run the source baseline

From the extracted review folder in PowerShell:

~~~powershell
New-Item -ItemType Directory -Path '.\results' -Force | Out-Null
Set-Location -LiteralPath '.\source'
$env:PYTHONPATH = "$PWD\src;$PWD\scripts"
$py = Join-Path $HOME 'Aether\aether-platform\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $py)) { throw 'Existing test Python is unavailable; see fallback.' }
& $py --version
& $py -m pytest -q tests/control tests/test_workbench_pad_gestures.py 2>&1 |
    Tee-Object -FilePath '..\results\baseline-windows.txt'
"pytest exit status: $LASTEXITCODE"
~~~

Fallback: create a new virtual environment **inside the extracted source folder** with an existing Python 3.11+ interpreter, then install this snapshot’s test dependencies there using <venv-python> -m pip install -e ".[dev]" only if package downloads are approved. On Linux, set PYTHONPATH=src:scripts and run the same pytest targets with that venv interpreter. Don’t use a Linux result to claim Windows behavior. Don’t install a virtual controller driver for this baseline. If dependencies cannot be resolved, report the exact missing dependency and continue with static review.

## 5. MSI wiring and where to look

| Layer | Verified location or snapshot entry point | Role |
| --- | --- | --- |
| Desktop shortcut | Æther Game Companion → %LOCALAPPDATA%\AetherGameCompanion\Launch-Aether.cmd | Starts the live workbench; not required for this review |
| Live workbench | %USERPROFILE%\Aether\game-workbench, base 5752dbc plus local changes | Owner’s working copy; leave untouched |
| Existing runtime | %USERPROFILE%\Aether\aether-platform\.venv\Scripts\python.exe | Interpreter for the staged test run |
| Catalog and launch | source/scripts/game_catalog.py → ranger_console.py: open_library / launch_game → native_view.py | Selected profile to child process/window. Launcher handoff is not proof of attachment |
| Player controls | raw_pad.py → pad_gestures.py → ranger_console.py: poll_physical / hand_back / stop | Physical device and authority, separate from virtual output |
| Companion controls | ranger_console.py: await_focus / step_tick → src/aether/control/governor.py → adapters.py or kbm.py → OS → receiver | Treat emission and receiver response as separate boundaries |
| Display | controller_profiles.py → controller_overlay.py and dualsense-pr-outline.png | Physical-family layout plus emitted-frame glow, not a receipt |
| Live diagnostics | %LOCALAPPDATA%\AetherGameCompanion\runs\<run-id>\events.jsonl | Owner-only. Never upload raw logs; collect minimal new fixture events instead |

**Do not start the installed shortcut to smoke-test the snapshot.** It points at the live checkout. If reviewing the staged UI, redirect LOCALAPPDATA only in the fixture shell to a new directory inside the extracted workspace so the copy writes its own runs; restore it or close that shell afterward. Keep the synthetic catalog. The current workbench can attempt to open a virtual adapter on startup. First use a fixture-only entry point or a dry-run adapter in the staged copy, and get Curtis's approval before opening an existing virtual device. Do not install drivers or touch system settings as a workaround.

## 6. How to act on the ten review tasks

1. **Input delivery.** Create a disposable native Windows receiver in the staging folder that moves a marker and logs only events for that fixture. Establish standalone keyboard input first; if an existing and approved virtual pad is available, use a separate receiver path for that pad. Verify the intended PID/HWND and foreground before any output. Then test through the snapshot’s actual dispatch path with a single bounded intent. Record intent, allow/deny, adapter emission, receiver receipt and marker movement under one run ID. Use a no-command negative control and a wrong-focus rejection case without sending input to the unrelated window. A fixture that calls the adapter directly validates the adapter only, not the console path.
2. **Handoff/STOP.** Start dry-run. Check 3s takeover, 5s handback, release-and-repress, early release, and continuous hold. Race STOP, disconnect and focus loss against waiting actions. Require neutral and prove the receiver does not respond again without explicit re-arm. Curtis operates the physical controller if needed.
3. **Viewport.** Use two synthetic windows with the same caption and distinct PIDs. Test ownership, exact matching, focus, resize, restore, crash, and exit. Log window parent and identity; compare the same fixture standalone and hosted. Report latency only if measured, and specify what the timing did and did not measure.
4. **Interaction.** Have Curtis click STOP, scroll the library, move focus with Tab, type into the composer and use Enter and numpad Enter. Repeat after the synthetic child takes focus. Test a second DPI setting only if permitted. Require an actual action rather than a callback registration.
5. **Catalog.** Generate fake installed/missing/duplicate entries and malformed metadata in the staging folder. Keep actual storefront manifests and accounts out of scope. Demand distinct “launch requested”, “window found”, “attached” and “ready” evidence.
6. **PR overlay.** Compare attached art to the staged UI. Check neutral and independent highlights, narrow/DPI sizing, and unsupported-device fallback. Mark the physical device, display profile, and game-facing adapter separately. Emitted-frame glow is not independent validation.
7. **Accessibility.** Walk through Guide, Demonstration, Coaching and Player Driving with the fixture. Separate controls that work from placeholders. Recommend an alternate to long holds and a non-color-only authority signal.
8. **Autonomy.** Define a neutral marker course with an obstacle, a moved start, a visible success rule, and a cue-loss trial. Decide what observable result would rule out fixed playback. Do not call this complete if it exists only as a design.
9. **Diagnostics.** Collect minimal local evidence: run ID, monotonic time, stage, foreground match, authority, decision/reason and receiver outcome. Use labels for synthetic targets, not personal paths, raw input traces, video, or live logs. Return only reviewed text.
10. **Architecture decision.** Compare hardened native hosting, a standalone-window diagnostic baseline, and supported integration when available. State which fails the one-visible-surface requirement. Recommend the smallest experiment that could change your recommendation.

## 7. Stop conditions and return package

Stop sending fixture input on focus mismatch, loss of STOP, an unexpected window, disconnect, or any lock on Curtis's desktop. Stop before installing drivers, changing permissions, accessing a live title, using additional machines, or editing the live installation. Keep all changes and results in the staged copy. No commits pushed.

Return results/REVIEW.md, results/TEST-MATRIX.md and short sanitized evidence excerpts. Start with three blockers. For each finding give file/symbol, reproduction, expected vs. observed, scope (static, synthetic, or hardware), confidence, and a test that could prove you wrong. Put nonexecuted tests under “Not run”; record why and what Curtis can run. Give a prioritized repair plan, diffs only if asked, and a short list of work you deliberately deferred. Curtis decides whether to share any output.
