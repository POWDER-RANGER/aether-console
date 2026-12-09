"""NitroGen autonomous MGS trial. Game-only input, memory-only frames."""

import ctypes
import hashlib
import io
import json
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mgs_campaign import load_campaign, next_reference
from mgs_cover_policy import CoverPolicy
from mgs_dock_brain import DockBrain, scene_motion
from mgs_intel import DIRS, load_crate_turn, load_intel
from mgs_landmark import Cue, crate_rail_seen
from mgs_patrol_clock import PatrolClock, cone_centers
from mgs_pulse_learner import PulseLearner
from mgs_scene_retry import Stable, continue_selected, dock_spawn, dock_spawn_metrics
from mgs_window import u
from nitrogen.shared import BUTTON_ACTION_TOKENS
from probe_mgs_frame import capture, exact
from probe_nitrogen import SHA, InferenceSession, np, torch

from aether.control.intent import GamepadFrame
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter

hwnd = int(sys.argv[1])
checkpoint = Path(sys.argv[2])
play = "--bounded-play" in sys.argv[3:]
if not play:
    raise SystemExit("Explicit live-play flag required")
u.GetAsyncKeyState.argtypes = (ctypes.c_int,)
u.GetAsyncKeyState.restype = ctypes.c_short


def focused():
    return (
        exact(hwnd) and u.IsWindowVisible(hwnd) and u.GetAncestor(hwnd, 2) == hwnd and u.GetForegroundWindow() == hwnd
    )


def stopped():
    return not focused() or bool(u.GetAsyncKeyState(0x1B) & 0x8001) or ("stop_file" in globals() and stop_file.exists())


if not exact(hwnd):
    raise RuntimeError("Game target no longer matches")
route, KEYS, cover_opts, intel_hash = load_intel()
campaign = load_campaign()
print(
    "CAMPAIGN",
    json.dumps(
        {"visits": len(campaign["visits"]), "next_reference": next_reference(campaign, campaign["anchors"]["start"])}
    ),
    flush=True,
)
print("INTEL", json.dumps({"sha256": intel_hash, "waypoints": len(route), "cover": True}), flush=True)
with checkpoint.open("rb") as f:
    if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
        raise RuntimeError("Checkpoint digest mismatch")
if torch.serialization.get_unsafe_globals_in_checkpoint(checkpoint):
    raise RuntimeError("Unexpected pickle globals")
original = torch.load


def restricted(path, *args, **kwargs):
    if not isinstance(path, (str, Path)) or Path(path).resolve() != checkpoint.resolve():
        raise RuntimeError("Unexpected checkpoint")
    return original(path, *args, **dict(kwargs, weights_only=True, mmap=True))


adapter = KeyboardMouseAdapter(KbmMapping(tuple(KEYS.items()) + (("START", 13),), (), ()), focus=focused)
brain = DockBrain(route)
crate_turn = load_crate_turn()
clock = PatrolClock(Path(__file__).with_name("mgs-dock-patrol-clock.json"), "gog2000-normal:" + intel_hash)
cue = Cue(crate_turn)
cover = CoverPolicy(**cover_opts)
learner = PulseLearner(Path(__file__).with_name("mgs-dock-learned-pulses.json"))
last_arm = None
budget = 82.0
retry_limit = 2
restarted = 0
retry_wait_s = 15.0
spawn_wait_s = 18.0

stop_file = Path(__file__).with_suffix(".stop")
deadline = time.monotonic() + budget
total_deadline = time.monotonic() + 3 * budget + 2 * (retry_wait_s + spawn_wait_s)
counts = {
    "decision": 0,
    "model_direction": 0,
    "crawl": 0,
    "radar_wait": 0,
    "neutral": 0,
    "emitted": 0,
    "wall_probes": 0,
    "knocks": 0,
    "retreats": 0,
}
last_crawl = 0.0
crawl_active = False
t0 = time.monotonic()
reason = "time_budget"


def radar_block(im, action):
    # Crop calibrated in game-client coordinates, not desktop coordinates.
    a = np.asarray(im.resize((320, 240))).astype(np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(a, 2, 0)
    if np.count_nonzero((r > 85) & (r > 2 * g + 25) & (r > 2 * b + 25)) > 80:
        return "alert"
    cone = (b > 59) & (g > 47) & (b - r > 24) & (g - r > 21)
    # Avoid the immediate path if a cyan vision cone covers multiple pixels.
    dirs = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
    if action not in dirs:
        return None
    y, x = np.indices(cone.shape)
    x = x - 35
    y = y - 26
    dx, dy = dirs[action]
    along = x * dx + y * dy
    across = x * dy - y * dx
    if np.count_nonzero(cone & (along >= 0) & (along <= 12) & (abs(across) <= 4)) >= 6:
        return "cone"
    if np.count_nonzero(cone & (along >= 0) & (along <= 20) & (abs(across) <= 8)) >= 12:
        return "near_cone"
    return None


def frame():
    with redirect_stdout(io.StringIO()):
        return capture(hwnd)


def game_over(im):
    a = np.asarray(im.resize((160, 120))).astype(np.int16)
    outside = np.concatenate((a[:36].ravel(), a[82:].ravel()))
    q = a[41:72]
    return np.mean(outside) < 1 and np.count_nonzero((q[:, :, 1] > 20) & (q[:, :, 0] < 10)) > 45


def cover_action(latest):
    index = brain.index
    route_act = brain.route[index].action if index < len(brain.route) else None
    reads = {}

    def radar(key):
        if key not in reads:
            reads[key] = radar_block(latest, key)
        return reads[key]

    if index in cover.crossings or index == cover.knock_index:
        risk = radar(route_act)
        cones = cone_centers(latest) if risk != "alert" else []
        clock.observe(index, route_act, risk in ("cone", "near_cone", "alert"), cones)
        if counts["decision"] % 8 == 0:
            print(
                "PATROL",
                json.dumps(
                    {
                        "waypoint": index,
                        "scene_s": clock.elapsed(),
                        "live": risk,
                        "radar_cones": cones,
                        "forecast": clock.forecast(index, route_act),
                    }
                ),
                flush=True,
            )
    return cover.decide(index, route_act, radar, time.monotonic())


def play_cover(m, im):
    if m.direction:
        try:
            if stopped():
                return
            adapter.apply(GamepadFrame(buttons=frozenset({m.direction})))
            if m.kind == "knock":
                end = min(deadline, time.monotonic() + 0.11)
                while time.monotonic() < end and not stopped():
                    time.sleep(0.01)
                if stopped() or radar_block(frame(), None) == "alert":
                    return
                # Action while direction into wall remains held (PC Action is Space).
                adapter.apply(GamepadFrame(buttons=frozenset({m.direction, "EAST"})))
                counts["knocks"] += 1
            elif m.kind == "retreat":
                counts["retreats"] += 1
            else:
                counts["wall_probes"] += 1
            end = min(deadline, time.monotonic() + m.seconds)
            while time.monotonic() < end and not stopped():
                time.sleep(0.01)
        finally:
            adapter.neutral()
        if m.kind == "probe_wall" and not stopped():
            cover.wall_probe_result(scene_motion(im, frame()))
    else:
        time.sleep(min(0.25, m.seconds))
    print(
        "COVER",
        json.dumps({"waypoint": brain.index, "maneuver": m.kind, "direction": m.direction, "reaction": cover.reaction}),
        flush=True,
    )


def restart_from_failure(wait_s):
    global restarted, brain, cover, cue, last_arm, deadline
    adapter.neutral()
    if restarted >= retry_limit or stopped():
        return False
    confirm = Stable()
    end = min(total_deadline, time.monotonic() + wait_s)
    while time.monotonic() < end and not stopped():
        if confirm.check(continue_selected(frame())):
            seen = time.monotonic()
            try:
                adapter.apply(GamepadFrame(buttons=frozenset({"START"})))
                if not adapter.keys_down:
                    return False
                end_key = time.monotonic() + 0.12
                while time.monotonic() < end_key and not stopped():
                    time.sleep(0.01)
            finally:
                adapter.neutral()
            print(
                "RETRY",
                json.dumps(
                    {
                        "event": "continue_sent",
                        "attempt": restarted + 1,
                        "reaction_ms": round((time.monotonic() - seen) * 1000),
                    }
                ),
                flush=True,
            )
            break
        time.sleep(0.055)
    else:
        return False
    end = min(total_deadline, time.monotonic() + spawn_wait_s)
    stable = Stable()
    while time.monotonic() < end and not stopped():
        if stable.check(dock_spawn(frame())):
            clock.start()
            restarted += 1
            brain = DockBrain(route)
            cover = CoverPolicy(**cover_opts)
            cue = Cue(crate_turn)
            last_arm = None
            deadline = min(total_deadline, time.monotonic() + budget)
            print("RETRY", json.dumps({"event": "verified_dock_spawn", "restarts": restarted}), flush=True)
            return True
        time.sleep(0.10)
    print(
        "RETRY",
        json.dumps({"event": "spawn_not_verified", "metrics": dock_spawn_metrics(frame()) if not stopped() else None}),
        flush=True,
    )
    return False


u.GetAsyncKeyState(0x1B)
if "--resume-crate" in sys.argv[3:]:
    brain.index = crate_turn.from_index
    for _ in range(crate_turn.frames):
        if stopped():
            raise SystemExit("Crate resume: target is not ready")
        im = frame()
        ready = cue.step(im, brain.index, radar_block(im, None) == "alert")
        time.sleep(0.12)
    if not ready:
        raise SystemExit("Crate resume: landmark not confirmed; no input")
    brain.confirm_landmark(crate_turn.from_index, crate_turn.next_index)
    print("LANDMARK crate and rail confirmed; resuming at south turn", flush=True)
try:
    if not stopped() and continue_selected(frame()):
        if not restart_from_failure(retry_wait_s):
            raise SystemExit("Could not verify dock after Continue")
    with patch("torch.load", side_effect=restricted), patch("builtins.input", return_value=""):
        s = InferenceSession.from_ckpt(str(checkpoint), context_length=1)
    deadline = min(total_deadline, time.monotonic() + budget)
    with torch.inference_mode():
        while time.monotonic() < deadline and not stopped():
            im = frame()
            if continue_selected(im) or game_over(im):
                learner.learn(last_arm, -2)
                if restart_from_failure(retry_wait_s):
                    continue
                reason = "game_over_retry_unavailable"
                break
            if max(hi - lo for lo, hi in im.getextrema()) < 22:
                time.sleep(0.15)
                continue
            if radar_block(im, None) == "alert":
                learner.learn(last_arm, -2)
                m = cover_action(im)
                if m and m.kind == "retreat":
                    play_cover(m, im)
                if restart_from_failure(retry_wait_s):
                    continue
                reason = "alert after bounded retreat" if counts["retreats"] else "alert; no verified retreat"
                break
            if cue.step(im, brain.index):
                brain.confirm_landmark(crate_turn.from_index, crate_turn.next_index)
                print("LANDMARK crate reached; taking south turn", flush=True)
            if brain.index > crate_turn.next_index + 1 and crate_rail_seen(im):
                reason = "crate still visible after indicated crossing; no verified progress"
                if restart_from_failure(retry_wait_s):
                    continue
                break
            # Fast pre-check: while a cone remains in the mapped lane, do not wait for model inference.
            if brain.index in cover.crossings and radar_block(im, brain.route[brain.index].action) in (
                "cone",
                "near_cone",
            ):
                m = cover_action(im)
                if m and m.kind == "wait_crossing":
                    counts["radar_wait"] += 1
                    counts["decision"] += 1
                    time.sleep(0.11)
                    continue
            ts = time.monotonic()
            if brain.index in cover.crossings:
                # During a short radar window, the mapped crossing owns the direction.
                action = None
            else:
                with redirect_stdout(io.StringIO()):
                    a = s.predict(im)
                j = np.asarray(a["j_left"]).reshape(-1, 2)
                b = np.asarray(a["buttons"]).reshape(-1, len(BUTTON_ACTION_TOKENS))
                if not np.isfinite(j).all() or not np.isfinite(b).all():
                    reason = "invalid_prediction"
                    break
                scores = np.mean(b[:5], axis=0)
                dirs = DIRS
                action = max(dirs, key=lambda k: scores[BUTTON_ACTION_TOKENS.index(k)])
                origin = "model_dpad"
                if scores[BUTTON_ACTION_TOKENS.index(action)] < 0.55:
                    x, y = np.median(j[:5], axis=0)
                    origin = "model_stick_to_dpad"
                    action = (
                        None
                        if max(abs(x), abs(y)) < 0.25
                        else (
                            ("DPAD_RIGHT" if x > 0 else "DPAD_LEFT")
                            if abs(x) > abs(y)
                            else ("DPAD_DOWN" if y > 0 else "DPAD_UP")
                        )
                    )
            counts["decision"] += 1
            counts["model_direction"] += int(action is not None)
            model = action
            latest = frame()
            old_index = brain.index
            m = cover_action(latest)
            if m:
                if m.kind.startswith("stop"):
                    if restart_from_failure(retry_wait_s):
                        continue
                    reason = m.kind
                    break
                play_cover(m, latest)
                if m.kind == "retreat":
                    learner.learn(last_arm, -2)
                    if restart_from_failure(retry_wait_s):
                        continue
                    reason = "alert after bounded retreat"
                    break
                if m.kind != "resume":
                    continue
            action, hold, label = brain.choose(model, lambda candidate, latest=latest: radar_block(latest, candidate))
            if brain.stop:
                if "blocked" in brain.stop and restart_from_failure(retry_wait_s):
                    continue
                reason = brain.stop
                break
            if action and not stopped() and time.monotonic() < deadline:
                arm = None
                if action != "SOUTH" and "backtrack" not in label:
                    context = f"dock:{old_index}:{action}:{'agree' if model == action else 'disagree'}"
                    hold, arm = learner.choose(context, hold, brain.route[old_index].goal_s - brain.moved)
                    if arm:
                        last_arm = arm
                keys = {action}
                started = time.monotonic()
                try:
                    adapter.apply(GamepadFrame(buttons=frozenset(keys)))
                    counts["emitted"] += bool(adapter.keys_down)
                    counts["crawl"] += action == "SOUTH"
                    until = min(deadline, time.monotonic() + hold)
                    while time.monotonic() < until and not stopped():
                        time.sleep(0.01)
                finally:
                    adapter.neutral()
                elapsed = time.monotonic() - started
                if not stopped():
                    after = frame()
                    brain.observe(latest, after, elapsed)
                    if "backtrack" not in label:
                        cover.record(old_index, action, elapsed, scene_motion(latest, after))
                    if arm:
                        hazard = radar_block(after, None) == "alert" or game_over(after)
                        reward = (
                            -2 if hazard else min(1, elapsed * 2.8) if scene_motion(latest, after) >= 0.005 else -0.65
                        )
                        learner.learn(arm, reward)
            else:
                counts["neutral"] += 1
                counts["radar_wait"] += "radar" in label
                time.sleep(min(0.25, hold))
            if brain.index != old_index or counts["decision"] % 6 == 0:
                print(
                    "BRAIN",
                    json.dumps(
                        {
                            "step": counts["decision"],
                            "waypoint": old_index,
                            "state": label,
                            "model": model,
                            "sent": action,
                            "latency_ms": round((time.monotonic() - ts) * 1000),
                        }
                    ),
                    flush=True,
                )
        if stopped():
            reason = "escape_or_focus_loss"
finally:
    adapter.close()
    learner.save()
    clock.finish()
print(
    "RESULT",
    json.dumps(
        dict(counts, restarts=restarted, waypoint=brain.index, stop=reason, seconds=round(time.monotonic() - t0, 1))
    ),
    flush=True,
)
