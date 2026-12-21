"""RETIRED, do not run live: this sends input outside the Governor, which is the only output path.

Navigator runner: follows a recorded human trail using exact game state (read-only), driving the game window.

python nav_runner.py <hwnd> [--target stock] [--cap-s 240] [--trail <json>] [--human-run <jsonl>] [--no-record]

--human-run (or env AETHER_HUMAN_RUN): the recorded human run's rows ({"t":..,"s":[stage,x,y,z,life,alert,o2]}); it
gives the navigator the human's oxygen at every waypoint (the oxygen budget rule). Without it, and when the trail
points carry no "o2", only the absolute oxygen floor applies. The file stays outside the repo.

Input goes only through LatchedOutput + KeyboardMouseAdapter (one refusal neutralises everything), the same path
as agent_runner/dock_runner. Supervision decisions (skip, Continue, stall, stage change) live in nav_gate.Gate
so they are tested without the game. Stops: the stop file, focus loss, a time cap, the gate, the navigator.
Owner rules (2026-12-10): no watching cutscenes or Codec (a Space tap skips them), never standing still.
Never claims a clear: leaving the start stage is logged as a candidate, a person confirms from the recording.
Safe exit (2026-12-11): when the loop is about to end for a reason the runner itself may act on, and oxygen is below
full or falling, a bounded exit routine (Gate.before_stop / exit_check, Nav.exit_step) walks the player character out
of the water first, then everything is released as before. Stop file, focus loss, refused frames, telemetry loss and
exceptions never start it (nothing may be sent then). Every existing stop path is kept.
"""

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent.parent / "src"), str(HERE.parent.parent / "scripts")]

from dock_plan import FrameFeed  # noqa: E402
from game_target import get as get_target  # noqa: E402
from game_target import keymap  # noqa: E402
from mgs_dock_brain import scene_motion  # noqa: E402
from mgs_intel import load_intel  # noqa: E402
from nav_gate import Gate, run_safe_exit  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from recorder import DEFAULT_DIR  # noqa: E402
from recorder import name as video_name  # noqa: E402
from run_record import ModelUse, default_root, write_record  # noqa: E402
from scene_watch import classify  # noqa: E402
from telemetry import open_for_window  # noqa: E402
from trail import Nav, build_o2_profile  # noqa: E402
from winfocus import bring_to_front, u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STOP = HERE / "dock_runner.stop"
TRAIL = HERE.parent.parent / "game-packs" / "mgs1" / "dock-trail.json"
GAME = "mgs1-cargo-dock"
MODELS = (
    ModelUse("policy", "none", "none", {"brain": "recorded-trail navigator with exact game state, no model load"}),
)


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def load_o2_profile(points, path):
    """Human oxygen per waypoint from the human run file, or None (no file / unreadable: the budget rule is then off)."""
    if not path:
        return None
    try:
        rows = [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]
        return build_o2_profile(points, rows)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
        return None


def main():
    h = int(sys.argv[1])
    cap_s = float(arg("--cap-s", 240.0))
    target = get_target(arg("--target", "stock"))
    trail = json.loads(Path(arg("--trail", TRAIL)).read_text(encoding="utf-8"))
    human = arg("--human-run", os.environ.get("AETHER_HUMAN_RUN"))
    o2_profile = load_o2_profile(trail["points"], human)
    nav = Nav(trail["points"], trail["stage"], o2_profile=o2_profile)
    gate = Gate(trail["stage"])
    _, keys, _, _ = load_intel()
    keys = keymap(keys, target)
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    bring_to_front(h, 3.0)  # the guard below still stops the run if focus is lost afterwards
    t0 = time.monotonic()
    state = dict(steps=0, candidate=None, shots=[], last_mv=None, exit=None)
    why = None
    out = adapter = feed = tele_close = rec = None

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)

    def finish():
        for name, fn in (
            ("neutral", lambda: out and out.stop("exit")),
            ("adapter", lambda: adapter and adapter.close()),
            ("screenshot", save_shot),
            ("feed", lambda: feed and feed.stop()),
            ("recording", lambda: rec and ev("recording_stopped", **(rec.stop() or {}))),
            ("telemetry", lambda: tele_close and tele_close()),
        ):
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - every cleanup step runs even if one fails
                ev("cleanup_failed", step=name, error=str(e)[:200])
        try:
            ev("summary", **nav.summary())  # incl. guard_free_reach: furthest waypoint reached before any alert
        except Exception as e:  # noqa: BLE001
            ev("cleanup_failed", step="summary", error=str(e)[:200])
        ev("stop", why=why)
        outcome = "new_scene_candidate" if state["candidate"] is not None else f"stopped:{why}"
        try:
            path = write_record(
                GAME,
                "nav_runner",
                list(MODELS),
                outcome,
                extra=dict(
                    target=target.name,
                    waypoints=len(nav.pts),
                    reached_index=nav.i,
                    steps=state["steps"],
                    game_overs=gate.game_overs,
                    stuck_total=nav.stuck_total,
                    nav_summary=nav.summary(),
                    safe_exit=state["exit"],
                    o2_budget_profile=o2_profile is not None,
                    candidate_at=state["candidate"],
                    screenshots=state["shots"],
                    refused_frames=getattr(out, "refused", None),
                    seconds=round(time.monotonic() - t0, 1),
                    note="runner outcome only; a clear is decided from the screen",
                ),
            )
            ev("run_record", path=str(path), outcome=outcome)
        except Exception as e:  # noqa: BLE001
            ev("run_record_failed", error=str(e)[:300])

    def save_shot():
        frame = feed.latest()[0] if feed else None
        if frame is None:
            return
        root = default_root() / GAME
        root.mkdir(parents=True, exist_ok=True)
        p = root / f"{time.strftime('%Y%m%dT%H%M%S')}-nav-end.png"
        frame.save(p)
        state["shots"].append(str(p))

    try:
        try:
            tele, tele_close = open_for_window(h)
        except (ValueError, OSError, ImportError) as e:
            why = "telemetry_unavailable"
            ev("telemetry", status="unavailable", error=str(e)[:200])
            return
        ev("telemetry", status="open")
        if "--no-record" not in sys.argv:  # every attempt is recorded to the Aether-runs folder (outside the repo)
            n = len(list(DEFAULT_DIR.glob("*_nav_attempt*.mp4"))) + 1
            rec = target.recorder(str(video_name("nav", n)), h)
            ev("recording", started=rec.start(), path=str(rec.path))
        adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
        out = LatchedOutput(adapter, focused)
        feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
        if feed.wait_newer(0, timeout=3.0) is None:
            why = "no_frames"
            return

        def tap(button, secs=0.07):
            ok = out.apply(GamepadFrame(buttons=frozenset({button})))
            time.sleep(secs)
            out.neutral()
            return ok

        def run_move(mv):
            """Hold mv.buttons for mv.hold_s with 30 ms checks. Returns why it ended."""
            end = time.monotonic() + mv.hold_s
            while time.monotonic() < end:
                if STOP.exists():
                    return "stop_file"
                if not focused():
                    return "focus_loss"
                if not out.apply(GamepadFrame(buttons=mv.buttons)):
                    return "refused"
                time.sleep(0.03)
            out.neutral()
            return "ok"

        def safe_exit(cause):
            """Bounded exit routine before a stop (nav_gate.run_safe_exit). Never raises; releases the keys."""
            info = run_safe_exit(
                cause,
                read=tele.read,
                gate=gate,
                exit_step=nav.exit_step,
                now=time.monotonic,
                stop_requested=STOP.exists,
                focused=focused,
                run_move=run_move,
                emit=ev,
                release=out.neutral,
                t0=t0,
            )
            if info is not None:
                state["exit"] = info

        out.arm("nav_runner")
        ev("start", target=target.name, waypoints=len(nav.pts))
        while True:
            if STOP.exists():
                why = "stop_file"
                break
            if not focused():
                why = "focus_loss"
                break
            if time.monotonic() - t0 > cap_s:
                why = "cap"
                break
            gs = tele.read()
            _, label, seq = feed.latest()
            act = gate.decide(gs, label, seq, time.monotonic())
            if act.kind == "candidate":
                state["candidate"] = round(time.monotonic() - t0, 2)
                ev("new_scene_candidate", at=state["candidate"], via="game stage name", note=act.why)
                why = "new_scene_candidate"
                out.neutral()
                break
            if act.kind == "stop":
                why = act.why
                break
            if act.kind == "wait":
                if state["last_mv"] is not None and act.why == "telemetry miss":  # a short gap: keep the last heading
                    r = run_move(state["last_mv"])
                    if r != "ok":
                        why = r
                        break
                else:
                    time.sleep(0.08)
                continue
            if act.kind == "respawned":
                nav.reset()
                state["last_mv"] = None
                ev("respawn", game_overs=gate.game_overs)
                continue
            if act.kind in ("skip", "start"):
                if not tap("EAST" if act.kind == "skip" else "START", 0.06 if act.kind == "skip" else 0.12):
                    why = "refused"
                    break
                if act.kind == "start":
                    ev("game_over", n=gate.game_overs)
                time.sleep(0.12)
                continue
            mv = nav.step(gs)  # act.kind == "nav"
            state["steps"] += 1
            if state["steps"] % 4 == 0 or mv.kind != "move":
                ev(
                    "nav",
                    move=mv.kind,
                    buttons=sorted(mv.buttons),
                    why=mv.why,
                    pos=gs.pos(),
                    alert=gs.alert,
                    o2=(gs.raw or {}).get("o2"),
                    stage=gs.stage,
                    i=nav.i,
                    y=gs.y,
                    stance=(gs.raw or {}).get("stance"),
                    crouched=nav.crouched,
                    mode=nav.mode,
                    life=nav.lives,
                )
            if mv.kind == "done":  # defensive: the gate normally sees the stage change first
                state["candidate"] = round(time.monotonic() - t0, 2)
                why = "new_scene_candidate"
                break
            if mv.kind == "stop":
                why = mv.why
                break
            if mv.kind == "tap":
                if not all(tap(b, mv.hold_s) for b in mv.buttons):
                    nav.undo_tap()  # not delivered: do not commit the crouch state
                    why = "refused"
                    break
                time.sleep(0.12)
            else:
                state["last_mv"] = mv
                r = run_move(mv)
                if r != "ok":
                    why = r
                    break
        if why is not None and not why.startswith("exception"):
            safe_exit(why)  # asks the gate first: only a stop the runner may act on, with oxygen low or falling
    except Exception as e:  # noqa: BLE001 - report it, then release everything in finish()
        why = f"exception: {type(e).__name__}: {str(e)[:200]}"
    finally:
        finish()


if __name__ == "__main__":
    main()
