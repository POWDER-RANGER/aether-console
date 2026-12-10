"""Agent runner: the frame-based perceive-decide-act loop (agent_core + agent_loop) driving the real game.

python agent_runner.py <hwnd> [--target stock|route] [--cap-s 400]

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
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src")]

import agent_core as ac  # noqa: E402
from agent_loop import Loop  # noqa: E402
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
from winfocus import u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STALL_S = 15.0
STOP = HERE / "dock_runner.stop"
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
    target = get_target(arg("--target", "route"))
    route, keys, _, intel_hash = load_intel()
    keys = keymap(keys, target)
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    t0 = time.monotonic()
    root = default_root() / GAME
    failures_path = root / "agent_failures.json"

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)

    feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
    if feed.wait_newer(0, timeout=3.0) is None:
        feed.stop()
        raise SystemExit("no frames from the game window")

    def next_frame():
        got = feed.wait_newer(feed.latest()[2], timeout=1.0)
        return got[0] if got else feed.latest()[0]

    def watch():
        if STOP.exists():
            return "stop_file"
        if not focused():
            return "focus_loss"
        if time.monotonic() - t0 > cap_s:
            return "cap"
        if feed.stalled(STALL_S):
            return "stall_15s"
        return None

    def hold(action, max_s, release_on_cut, alert_abort, reason):
        started = time.monotonic()
        scene = (
            (lambda: feed.latest()[1] in ("alert", "continue"))
            if alert_abort
            else (lambda: feed.latest()[1] == "continue")
        )
        why, held, _checks = run_hold(
            HoldSpec(action, min(max_s, 30.0), reason=reason),
            {"stop": lambda: STOP.exists(), "focus": lambda: not focused(), "scene": scene},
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
    if "--no-takedown" not in sys.argv:
        goals, td_at = ac.insert_takedown(goals, TAKEDOWN_AFTER)
    agent = ac.Agent(goals)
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
        log=ev,
        progress=Progress(),
    )
    try:
        out.arm("agent_runner")
        ev("start", target=target.name, goals=len(agent.goals), remembered=len(agent.failures()))
        loop.run(feed.latest()[0])
    finally:
        out.stop("exit")
        adapter.close()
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
                                           steps=loop.steps, game_overs=loop.game_overs, lift_s=round(agent.lift_s, 1),
                                           idle_total_s=round(loop.idle_total_s, 1), holds=loop.holds[-400:],
                                           outcomes=agent.log[-400:], failures=agent.failures(),
                                           candidate_at=loop.candidate, screenshots=shots, refused_frames=out.refused,
                                           frames_captured=feed.seq, seconds=round(time.monotonic() - t0, 1),
                                           note="runner outcome only; a clear is decided from the screen"))  # fmt: skip
            ev("run_record", path=str(path), outcome=outcome)
        except Exception as e:  # noqa: BLE001 - the record must never hide the run's own result
            ev("run_record_failed", error=str(e)[:300])


if __name__ == "__main__":
    main()
