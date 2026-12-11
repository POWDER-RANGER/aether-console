"""Navigator runner: follows a recorded human trail using exact game state (read-only), driving the game window.

python nav_runner.py <hwnd> [--target stock] [--cap-s 240] [--trail <json>]

Input goes only through LatchedOutput + KeyboardMouseAdapter (one refusal neutralises everything), the same path
as agent_runner/dock_runner. Same safety: the stop file, focus loss, a time cap, a 15 s no-position-change stall.
Owner rules (2026-12-10): no watching cutscenes or Codec (a Space tap skips them), never standing still.
Never claims a clear: leaving the start stage is logged as a candidate, a person confirms from the recording.
"""

import json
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
from mgs_scene_retry import Stable, dock_spawn  # noqa: E402
from output_guard import LatchedOutput  # noqa: E402
from run_record import ModelUse, default_root, write_record  # noqa: E402
from scene_watch import classify  # noqa: E402
from telemetry import open_for_window  # noqa: E402
from trail import Nav  # noqa: E402
from winfocus import u  # noqa: E402

from aether.control.intent import GamepadFrame  # noqa: E402
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter  # noqa: E402

STOP = HERE / "dock_runner.stop"
TRAIL = HERE.parent.parent / "game-packs" / "mgs1" / "dock-trail.json"
GAME = "mgs1-cargo-dock"
MODELS = (
    ModelUse("policy", "none", "none", {"brain": "recorded-trail navigator with exact game state, no model load"}),
)
STALL_S = 15.0
MAX_GAME_OVERS = 3
SKIP_LABELS = ("codec", "no_radar", "black")


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main():
    h = int(sys.argv[1])
    cap_s = float(arg("--cap-s", 240.0))
    target = get_target(arg("--target", "stock"))
    trail = json.loads(Path(arg("--trail", TRAIL)).read_text(encoding="utf-8"))
    nav = Nav(trail["points"], trail["stage"])
    _, keys, _, _ = load_intel()
    keys = keymap(keys, target)
    focused = lambda: u.GetForegroundWindow() == h  # noqa: E731
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    out = LatchedOutput(adapter, focused)
    t0 = time.monotonic()

    def ev(kind, **kw):
        print(json.dumps(dict(t=round(time.monotonic() - t0, 2), kind=kind, **kw)), flush=True)

    tele, tele_close = open_for_window(h)
    ev("telemetry", status="open")
    feed = FrameFeed(lambda: target.frame(h), lambda im: classify(im)["label"], scene_motion).start()
    if feed.wait_newer(0, timeout=3.0) is None:
        feed.stop()
        raise SystemExit("no frames from the game window")

    def tap(button, secs=0.07):
        out.apply(GamepadFrame(buttons=frozenset({button})))
        time.sleep(secs)
        out.neutral()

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

    state = dict(game_overs=0, steps=0, last_move=time.monotonic(), last_pos=None, outcome=None, candidate=None)
    why = None
    out.arm("nav_runner")
    ev("start", target=target.name, waypoints=len(nav.pts))
    try:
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
            label = feed.latest()[1]
            if gs is not None and gs.life == 0:  # dead: Continue, then wait for the Dock to be playable again
                state["game_overs"] += 1
                ev("game_over", n=state["game_overs"])
                if state["game_overs"] > MAX_GAME_OVERS:
                    why = f"game over limit ({MAX_GAME_OVERS}) reached"
                    break
                st, end = Stable(3), time.monotonic() + 30
                while time.monotonic() < end and not STOP.exists():
                    tap("START", 0.12)
                    time.sleep(0.4)
                    g2 = tele.read()
                    if g2 is not None and g2.life and g2.stage == nav.stage and st.check(label_ok(feed)):
                        break
                nav.reset()
                ev("respawn")
                continue
            hunted = gs is not None and gs.alert in (2, 3)
            if label in SKIP_LABELS and not hunted:  # cutscene or Codec: skip, never watch
                tap("EAST", 0.06)
                time.sleep(0.12)
                continue
            mv = nav.step(gs)
            state["steps"] += 1
            if state["steps"] % 4 == 0 or mv.kind != "move":
                ev(
                    "nav",
                    kind_=mv.kind,
                    buttons=sorted(mv.buttons),
                    why=mv.why,
                    pos=gs.pos() if gs else None,
                    alert=gs.alert if gs else None,
                    o2=(gs.raw or {}).get("o2") if gs else None,
                    stage=gs.stage if gs else None,
                    i=nav.i,
                )
            if mv.kind == "done":
                state["candidate"] = round(time.monotonic() - t0, 2)
                ev("new_scene_candidate", at=state["candidate"], via="game stage name", note=mv.why)
                why = "new_scene_candidate"
                break
            if mv.kind == "stop":
                why = mv.why
                break
            r = tap_or_hold(mv, tap, run_move)
            if r != "ok":
                why = r
                break
            pos = gs.pos() if gs else None
            if (
                pos
                and state["last_pos"]
                and abs(pos[0] - state["last_pos"][0]) + abs(pos[1] - state["last_pos"][1]) > 40
            ):
                state["last_move"] = time.monotonic()
            state["last_pos"] = pos or state["last_pos"]
            if time.monotonic() - state["last_move"] > STALL_S and label not in SKIP_LABELS:
                why = "stall_15s"
                break
        if why == "new_scene_candidate":  # let the new scene play a few seconds on the recording, still skipping
            end = time.monotonic() + 6
            while time.monotonic() < end and not STOP.exists():
                tap("EAST", 0.06)
                time.sleep(0.3)
    finally:
        out.stop("exit")
        adapter.close()
        shots = []
        try:
            root = default_root() / GAME
            frame = feed.latest()[0]
            if frame is not None:
                root.mkdir(parents=True, exist_ok=True)
                p = root / f"{time.strftime('%Y%m%dT%H%M%S')}-nav-end.png"
                frame.save(p)
                shots.append(str(p))
        except Exception as e:  # noqa: BLE001
            ev("screenshot_failed", error=str(e)[:200])
        feed.stop()
        tele_close()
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
                    game_overs=state["game_overs"],
                    stuck_total=nav.stuck_total,
                    candidate_at=state["candidate"],
                    screenshots=shots,
                    refused_frames=out.refused,
                    seconds=round(time.monotonic() - t0, 1),
                    note="runner outcome only; a clear is decided from the screen",
                ),
            )
            ev("run_record", path=str(path), outcome=outcome)
        except Exception as e:  # noqa: BLE001
            ev("run_record_failed", error=str(e)[:300])


def label_ok(feed):
    im = feed.latest()[0]
    return im is not None and bool(dock_spawn(im)) or feed.latest()[1] in ("play", "dock_spawn")


def tap_or_hold(mv, tap, run_move):
    if mv.kind == "tap":
        for b in mv.buttons:
            tap(b, mv.hold_s)
        time.sleep(0.12)
        return "ok"
    r = run_move(mv)
    return "ok" if r == "ok" else r


if __name__ == "__main__":
    main()
