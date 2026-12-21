"""RETIRED, do not run live: this sends input outside the Governor, which is the only output path.

Agent runner: the frame-based perceive-decide-act loop (agent_core + agent_loop) driving the real game.

python agent_runner.py <hwnd> [--target stock|route|embedded] [--cap-s 400] [--host <console hwnd>] [--ctl <dir>]

--target embedded: the game is a child window inside the Æther Console (--host is the console's window). With
--ctl the console is the control surface: Take Control / Hand Back flip owner.txt, typed instructions arrive in
inbox.jsonl (directives.py) and the runner writes status.json for the console to show. The runner pauses (no
input, neutral) while the player owns control, while the player types in the context box, and while the console
is not in front; it ends the run only if that lasts too long, on STOP, or on the usual stall and cap.

Same safety plumbing as dock_runner.py: the stop file (dock_runner.stop, so the trial harness and the owner's
usual STOP both work), focus loss (latched), a 15 s no-visible-change stall, a time cap, and every hold's
safety checks every 50 ms. Output goes through LatchedOutput, so one refusal neutralises everything.

Differences from the scripted runner: goals end on what the screen shows (seconds of verified movement, the
camera cut for the pipe crawl), not on a timer; an alert is answered by a sidestep out of line of sight, never by
stopping or waiting; after the route Snake paces at the lift instead of stopping; a Game Over presses Continue
and restarts the route (twice at most). Scored failures are kept between attempts in agent_failures.json beside
the run records, so a move that drew an alert at a step is tried last there next time.

Never claims a clear. A run counts only at a visibly playable Heliport, which a person confirms from the
recording and the screenshots written next to the run record (outside the repository).
"""

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src"), str(HERE.parent.parent / "scripts")]

import agent_core as ac  # noqa: E402
import directives as dv  # noqa: E402
from agent_loop import Loop  # noqa: E402
from botlink import BOT, BotLink  # noqa: E402
from dock_plan import FrameFeed  # noqa: E402
from game_target import get as get_target  # noqa: E402
from game_target import keymap  # noqa: E402
from hold_control import HoldSpec, run_hold  # noqa: E402
from mgs_dock_brain import scene_motion  # noqa: E402
from mgs_intel import load_intel  # noqa: E402
from mgs_scene_retry import Stable, dock_spawn  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from run_record import ModelUse, default_root, write_record  # noqa: E402
from scene_watch import Progress, classify  # noqa: E402
from telemetry import open_for_window  # noqa: E402
from winfocus import u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STALL_S = 15.0
PAUSE_TYPING_MAX_S = 600.0  # the player typing in the context box
PAUSE_PLAYER_MAX_S = 1800.0  # the player driving after Take Control
PAUSE_BACKGROUND_MAX_S = 120.0  # the console not in front: no pixels, no keys
POLICY = HERE / "dock-directives.json"
STOP = HERE / "dock_runner.stop"  # shared trial-harness stop; BotLink adds a per-console-session request
GAME = "mgs1-cargo-dock"
MODELS = (ModelUse("policy", "none", "none", {"brain": "frame-based agent (agent_core), no model load"}),)


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


TAKEDOWN_AFTER = "Align on north edge"  # the takedown step is inserted after this route step


def shift_failures(failures, at):
    """Failures are saved by route step; the takedown step added at `at` pushes later steps down by one."""
    return [(s + 1 if s >= at else s, m, p) for s, m, p in failures]


def unshift_failures(failures, at):
    return [(s - 1 if s > at else s, m, p) for s, m, p in failures if s != at]


def load_failures(path):
    try:
        return [tuple(x) for x in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def main():
    h = int(sys.argv[1])
    cap_s = float(arg("--cap-s", 400.0))
    host = int(arg("--host", 0)) or None
    target = get_target(arg("--target", "route"), host)
    embedded = target.name == "embedded"
    link = BotLink(arg("--ctl", "")) if "--ctl" in sys.argv else None
    try:
        policy = json.loads(Path(arg("--policy", POLICY)).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        policy = {}
    route, keys, _, intel_hash = load_intel()
    keys = keymap(keys, target)
    if embedded:
        focused = lambda: target.focused(h)  # noqa: E731 - the game child holds the keyboard focus
    else:
        focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    t0 = time.monotonic()
    root = default_root() / GAME
    failures_path = root / "agent_failures.json"

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)
        if link and kind == "decision":
            line = f"{agent.describe()} | {kw.get('reason', '')}"
            link.write_status(line=line, scene=kw.get("scene"), owner="bot", phase=kw.get("phase"), step=kw.get("step"))
        elif link and kind in ("game_over", "respawn", "stop", "run_record"):
            link.write_status(line=f"{kind}: {kw.get('why') or kw.get('outcome') or kw.get('n') or ''}", owner="bot")

    state = {"grace": 0.0, "paused_s": 0.0}

    def pause_reason():
        """Why the bot must not send input right now, or None. Safe by construction: while this returns a reason
        nothing is pressed and the output is neutral."""
        if link and link.owner() != BOT:
            return "player has control", PAUSE_PLAYER_MAX_S
        if embedded and not target.console_in_front():
            return "console not in front", PAUSE_BACKGROUND_MAX_S
        if embedded and not focused():
            return "player is typing in the context box", PAUSE_TYPING_MAX_S
        return None

    def stop_requested():
        return STOP.exists() or bool(link and link.stop_requested())

    def intake():
        for m in link.read_new() if link else ():
            acks = agent.apply(dv.parse(str(m.get("text", ""))))
            ev("directive", text=str(m.get("text", ""))[:200], acks=acks)
            link.write_status(line=" ".join(acks) or "noted", owner="bot", ack=True)

    feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
    if feed.wait_newer(0, timeout=3.0) is None:
        feed.stop()
        raise SystemExit("no frames from the game window")

    tele, tele_close, tele_state, tele_reader = None, (lambda: None), {"last": None}, None
    if "--no-telemetry" not in sys.argv:
        try:
            tele_reader, tele_close = open_for_window(h)
            ev("telemetry", status="open", evidence="read-only; see game-packs/mgs1/telemetry-profile.json")

            def tele():
                gs = tele_reader.read()
                tele_state["last"] = gs
                return gs
        except (ValueError, OSError, ImportError) as e:
            ev("telemetry", status="unavailable", why=str(e)[:200], note="screen-only")

    def next_frame():
        got = feed.wait_newer(feed.latest()[2], timeout=1.0)
        return got[0] if got else feed.latest()[0]

    def watch():
        nonlocal t0
        if stop_requested():
            return "stop_file"
        intake()
        why = pause_reason()
        if why:
            out.stop("paused")  # neutral now; re-armed below when control comes back
            began = time.monotonic()
            while True:
                if stop_requested():
                    return "stop_file"
                intake()
                why = pause_reason()
                if why is None:
                    break
                spent = time.monotonic() - began
                if spent > why[1]:
                    return "focus_loss" if "console" in why[0] or "typing" in why[0] else "player_control_too_long"
                if link:
                    link.write_status(line=f"paused: {why[0]}", owner="player" if "player has" in why[0] else "bot")
                time.sleep(0.1)
            gap = time.monotonic() - began
            t0 += gap  # time under the player's hands does not count against the cap
            state["grace"] = time.monotonic() + 3.0
            out.arm("resume")
            ev("resumed", paused_s=round(gap, 1))
        if not embedded and not focused():
            return "focus_loss"
        if time.monotonic() - t0 > cap_s:
            return "cap"
        if time.monotonic() > state["grace"] and feed.stalled(STALL_S):
            return "stall_15s"
        return None

    def hold(action, max_s, release_on_cut, alert_abort, reason):
        started = time.monotonic()

        def hunted():
            gs = tele_reader.read() if tele_reader is not None else None
            return gs is not None and gs.alert == 3  # the game's own alert flag, read live (50 ms checks)

        scene = (
            (lambda: feed.latest()[1] in ("alert", "continue") or hunted())
            if alert_abort
            else (lambda: feed.latest()[1] == "continue")
        )
        why, held, _checks = run_hold(
            HoldSpec(action, min(max_s, 30.0), reason=reason),
            {
                "stop": stop_requested,
                "player": lambda: pause_reason() is not None,  # take-control, typing, console behind: release at once
                "focus": lambda: not embedded and not focused(),
                "scene": scene,
            },
            (lambda: feed.cut_since(started)) if release_on_cut else None,
            time.monotonic,
            time.sleep,
            lambda a: out.apply(GamepadFrame(buttons=frozenset({a}))),
            out.neutral,
        )
        ev("hold", action=action, reason=reason, end=why, held_s=round(held, 2))
        return why, held

    def restart():
        out.apply(GamepadFrame(buttons=frozenset({"START"})))
        time.sleep(0.12)
        out.neutral()
        st = Stable(3)
        end = time.monotonic() + 25
        seq = feed.latest()[2]
        while time.monotonic() < end:
            got = feed.wait_newer(seq, timeout=1.0)
            if got and st.check(dock_spawn(got[0])):
                ev("respawn")
                return True
            seq = got[2] if got else seq
        return False

    goals = ac.goals_from_route(route)
    td_at = -1
    if "--takedown" in sys.argv:  # off by default (2026-12-10): the takedown steps walk toward an armed guard
        goals, td_at = ac.insert_takedown(goals, TAKEDOWN_AFTER)
    agent = ac.Agent(goals, policy=policy, stealth="--no-stealth" not in sys.argv)
    agent.remember(shift_failures(load_failures(failures_path), td_at) if td_at >= 0 else load_failures(failures_path))
    loop = Loop(
        agent,
        next_frame=next_frame,
        hold=hold,
        restart=restart,
        classify=classify,
        motion=scene_motion,
        watch=watch,
        clock=time.monotonic,
        sleep=time.sleep,
        log=ev,
        progress=Progress(),
        telemetry=tele,
    )
    try:
        out.arm("agent_runner")
        ev("start", target=target.name, goals=len(agent.goals), remembered=len(agent.failures()))
        loop.run(feed.latest()[0])
    finally:
        out.stop("exit")
        adapter.close()
        tele_close()
        shots = []
        try:  # screenshots for the person who confirms (or rejects) a Heliport; outside the repository
            frame = feed.latest()[0]
            if frame is not None:
                root.mkdir(parents=True, exist_ok=True)
                p = root / f"{time.strftime('%Y%m%dT%H%M%S')}-agent-end.png"
                frame.save(p)
                shots.append(str(p))
        except Exception as e:  # noqa: BLE001 - a screenshot must never hide the run's own result
            ev("screenshot_failed", error=str(e)[:200])
        feed.stop()
        try:
            root.mkdir(parents=True, exist_ok=True)
            failures_path.write_text(
                json.dumps(unshift_failures(agent.failures(), td_at) if td_at >= 0 else agent.failures()),
                encoding="utf-8",
            )
        except OSError as e:
            ev("failures_not_saved", error=str(e)[:200])
        why = loop.why or "ended"
        outcome = "new_scene_candidate" if loop.candidate is not None else f"stopped:{why}"
        try:
            path = write_record(GAME, "agent_runner", list(MODELS), outcome,
                                extra=dict(target=target.name, intel_sha256=intel_hash, phase=agent.phase,
                                           step_index=agent.index, goals=len(agent.goals), takedown=agent.takedown_result,
                                           takedown_at=td_at, score=round(agent.score, 2),
                                           stealth=agent.stealth, waits_s=round(loop.waits_s, 1), policy_steps=len(policy.get("steps", {})),
                                           steps=loop.steps, game_overs=loop.game_overs, lift_s=round(agent.lift_s, 1),
                                           idle_total_s=round(loop.idle_total_s, 1), telemetry=tele is not None, stages=loop.stage_seen, holds=loop.holds[-400:],
                                           outcomes=agent.log[-400:], failures=agent.failures(),
                                           candidate_at=loop.candidate, screenshots=shots, refused_frames=out.refused,
                                           frames_captured=feed.seq, seconds=round(time.monotonic() - t0, 1),
                                           note="runner outcome only; a clear is decided from the screen"))  # fmt: skip
            ev("run_record", path=str(path), outcome=outcome)
        except Exception as e:  # noqa: BLE001 - the record must never hide the run's own result
            ev("run_record_failed", error=str(e)[:300])


if __name__ == "__main__":
    main()
