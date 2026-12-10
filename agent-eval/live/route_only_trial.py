"""Bounded GOG Cargo Dock trial; route policy only, no recording/model."""

import argparse
import contextlib
import io
import json
import time
from pathlib import Path

import numpy as np
from mgs_campaign import load_campaign
from mgs_dock_brain import DockBrain, Step, scene_motion
from mgs_intel import load_crate_turn, load_intel
from mgs_landmark import Cue, crate_rail_seen
from mgs_scene_retry import Stable, continue_selected, dock_spawn, dock_spawn_metrics
from mgs_walkthrough_context import context_for
from mgs_window import exact, u
from probe_mgs_frame import capture
from scene_watch import Progress, classify

from aether.control.governor import Governor
from aether.control.intent import Delegation, GamepadFrame, IntentPacket, Source
from aether.control.intent_log import IntentLog
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter
from aether.control.motor import MotorModel, MotorProfile
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch


def hazard(im, action, narrow=False, translucent=False):
    ar = np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(ar, 2, 0)
    if np.count_nonzero((r > 85) & (r > 2 * g + 25) & (r > 2 * b + 25)) > 80:
        return "alert"
    dirs = {"DPAD_UP": (0, -1), "DPAD_DOWN": (0, 1), "DPAD_LEFT": (-1, 0), "DPAD_RIGHT": (1, 0)}
    if action not in dirs:
        return None
    cone = (b > 59) & (g > 47) & (b - r > 24) & (g - r > 21)
    if translucent:
        # Blue floor underneath the translucent radar satisfied the old color-only mask.
        cone = (g >= 120) & (b >= 145) & (g - r >= 55) & (b - r >= 80)
    y, x = np.indices(cone.shape)
    x, y = x - 35, y - 26
    dx, dy = dirs[action]
    along, across = x * dx + y * dy, x * dy - y * dx
    if np.count_nonzero(cone & (along >= 0) & (along <= 12) & (abs(across) <= 4)) >= (3 if translucent else 6):
        return "cone"
    if not narrow and np.count_nonzero(cone & (along >= 0) & (along <= 20) & (abs(across) <= 8)) >= (
        6 if translucent else 12
    ):
        return "near_cone"
    return None


def east_of_crate(im):
    a = np.asarray(im.resize((320, 240)).convert("RGB"), dtype=float)

    def rgb(x, y, w, h):
        return np.median(a[y : y + h, x : x + w], axis=(0, 1))

    top = rgb(135, 49, 39, 16)
    face = rgb(135, 65, 39, 30)
    bags = rgb(90, 61, 29, 33)
    aisle = rgb(190, 49, 27, 44)
    water = rgb(115, 165, 50, 20)
    return bool(
        75 < top[1] < 120
        and 30 < face[1] < 72
        and top[1] - face[1] > 30
        and bags[1] < 43
        and aisle[2] - aisle[0] > 21
        and water[1] - water[0] > 20
    )


EAST_LUMA = np.array(
    [
        [49, 48, 39, 35, 26, 30, 34, 43, 35, 48, 33, 37],
        [52, 74, 57, 44, 33, 42, 46, 47, 41, 58, 37, 35],
        [53, 51, 46, 39, 29, 33, 40, 40, 45, 54, 46, 40],
        [70, 56, 22, 19, 18, 17, 17, 29, 53, 58, 60, 47],
        [60, 53, 27, 26, 24, 23, 27, 42, 50, 49, 50, 46],
        [53, 42, 34, 29, 28, 31, 37, 44, 43, 44, 34, 42],
    ],
    dtype=float,
)


def east_aisle_seen(im):
    a = np.asarray(im.resize((320, 240)).convert("L"), dtype=float)
    for dx in (0, -4, 4, -8, 8):
        m = np.array(
            [[a[y : y + 13, x + dx : x + 16 + dx].mean() for x in range(20, 284, 22)] for y in range(30, 130, 17)]
        )
        if np.mean(np.abs(m - EAST_LUMA)) < 5 and np.corrcoef(m.ravel(), EAST_LUMA.ravel())[0, 1] > 0.87:
            return True
    return False


class ClearWindow:
    def __init__(self, seconds):
        self.seconds = seconds
        self.clear_since = None

    def ready(self, clear, t):
        if not clear:
            self.clear_since = None
            return False
        if self.clear_since is None:
            self.clear_since = t
        return t - self.clear_since >= self.seconds


def main():
    p = argparse.ArgumentParser()
    p.add_argument("hwnd", type=int)
    p.add_argument("run", type=Path)
    p.add_argument("--live", action="store_true")
    p.add_argument("--pipe-narrow", action="store_true")
    p.add_argument("--pipe-hold", type=float, default=0.48)
    p.add_argument("--settle", type=float, default=0.035)
    p.add_argument("--clear-window", type=float, default=0.0)
    p.add_argument("--translucent-aware", action="store_true")
    p.add_argument("--crate-east", action="store_true")
    p.add_argument("--north-pass", action="store_true")
    p.add_argument("--from-east-aisle", action="store_true")
    p.add_argument("--aisle-cue", action="store_true")
    p.add_argument("--deadline", type=float, required=True)
    p.add_argument("--walkthrough-atlas", type=Path)
    p.add_argument("--lift-reference", type=Path)
    p.add_argument("--walkthrough-only", action="store_true")
    a = p.parse_args()
    briefing = None
    if a.walkthrough_atlas:
        atlas = load_campaign(a.walkthrough_atlas)
        briefing = context_for(atlas, atlas["anchors"]["start"], "dock", a.lift_reference)
    if a.walkthrough_only:
        if briefing is None:
            p.error("--walkthrough-only requires --walkthrough-atlas")
        print(json.dumps(briefing, indent=2))
        return
    if not a.live or not exact(a.hwnd) or not 0.30 <= a.pipe_hold <= 0.80 or not 0.02 <= a.settle <= 0.30:
        raise SystemExit("refused: target or bounded parameters not verified")
    h = a.hwnd
    a.run.mkdir(parents=True, exist_ok=False)

    def focused():
        return bool(u.GetForegroundWindow() == h and exact(h) and u.IsWindowVisible(h) and u.GetAncestor(h, 2) == h)

    def stop_reason():
        if time.time() >= a.deadline:
            return "wall deadline"
        if not focused():
            return "focus loss"
        if u.GetAsyncKeyState(0x1B) & 0x8000:
            return "Escape STOP"
        if (a.run / "STOP").exists():
            return "STOP file"
        return None

    def log(kind, **kw):
        row = dict(kind=kind, t=round(time.monotonic(), 4), **kw)
        print(json.dumps(row), flush=True)
        with (a.run / "run.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def obs():
        with contextlib.redirect_stdout(io.StringIO()):
            return capture(h)

    route, keys, _, digest = load_intel()
    if a.north_pass:
        route = route[:14] + (Step("Advance along verified east aisle toward north cover", "DPAD_UP", 2.50, True),)
    brain = DockBrain(route)
    crate = load_crate_turn()
    cue = Cue(crate)
    if not focused():
        raise SystemExit("game is not foreground")
    adapter = KeyboardMouseAdapter(KbmMapping(tuple(keys.items()) + (("START", 13),), (), ()), focus=focused)
    kill = KillSwitch(a.run / "STOP")
    motor = MotorModel(MotorProfile(humanize=False))
    gov = Governor(
        GovernorConfig(allow_menu_buttons=True), motor, adapter, IntentLog(a.run / "governor.jsonl"), kill, focused
    )
    seq = 0
    neutral = GamepadFrame.neutral()

    def alive():
        why = stop_reason()
        if why:
            kill.trip(why)
        return not kill.tripped and not gov.policy.halted

    def pulse(action, secs, note):
        nonlocal seq
        if not alive():
            return False
        seq += 1
        now = time.monotonic()
        f = GamepadFrame(buttons=frozenset({action}))
        tick = 0.020
        n = min(40, max(2, round(secs / tick)))
        packet = IntentPacket(
            seq=seq,
            source=Source.REFLEX,
            created_at=now,
            ttl_ms=200,
            frames=(f,) * n + (neutral,),
            frame_dt_ms=tick * 1000,
            delegation_id="owner-live-dock",
            note=note,
        )
        allowed = gov.stats["allowed"]
        gov.handle("intent", packet.to_dict())
        if gov.stats["allowed"] == allowed:
            log("denied", action=action)
            return False
        until = now + (n + 1) * tick
        sent = False
        while time.monotonic() < until and alive():
            frame = gov.tick()
            sent = sent or (action in frame.buttons and bool(adapter.keys_down))
            time.sleep(0.006)
        gov.tick()
        log("pulse", waypoint=brain.index, action=action, seconds=n * tick, sent=sent)
        return sent and alive()

    reason = "finished"
    try:
        if not alive():
            return
        # Arm for this explicitly requested, exact-window attempt only.
        gov.handle(
            "grant",
            Delegation(
                id="owner-live-dock",
                scope="full_autopilot",
                granted_at=time.monotonic(),
                expires_at=time.monotonic() + min(115, max(0, a.deadline - time.time())),
            ).to_dict(),
        )
        stable = Stable(3)
        pre = obs()
        if a.from_east_aisle:
            for _ in range(3):
                im = obs()
                if not alive() or classify(im)["label"] != "play" or not east_aisle_seen(im):
                    raise RuntimeError("east aisle not confirmed")
                time.sleep(0.055)
            log("verified_east_aisle_segment")
            brain.index = 13
        else:
            if continue_selected(pre) and continue_selected(obs()):
                if not pulse("START", 0.12, "verified Continue"):
                    raise RuntimeError("Continue not accepted")
            deadline = time.monotonic() + 18
            while alive() and time.monotonic() < deadline:
                im = obs()
                if stable.check(dock_spawn(im)):
                    break
                time.sleep(0.04)
            else:
                log("unknown_start", scene=classify(obs()), metrics=dock_spawn_metrics(obs()))
                raise RuntimeError("could not verify dock spawn")
        log("start", profile=digest, pipe_narrow=a.pipe_narrow, pipe_hold=a.pipe_hold, settle=a.settle)
        if briefing is not None:
            log("walkthrough_reference", context=briefing)
        wall = time.monotonic() + 85
        gate = ClearWindow(a.clear_window)
        east_frames = 0
        aisle_frames = 0
        edge = -1
        edge_until = 0
        static = 0
        progress = Progress()
        if not a.from_east_aisle:
            progress.step(0, classify(im))
        run0 = time.monotonic()
        while time.monotonic() < wall and alive():
            im = obs()
            if continue_selected(im):
                reason = "game over"
                break
            if brain.index != edge:
                gate.clear_since = None
                edge = brain.index
                edge_until = min(wall, time.monotonic() + (8 if edge <= 4 else 10))
                static = 0
                log(
                    "waypoint_candidate",
                    index=edge,
                    name=route[edge].name if edge < len(route) else "elevator approach",
                )
            if hazard(im, None) == "alert":
                reason = "alert"
                break
            if edge >= len(route):
                reason = "route timed out at elevator approach; not verified"
                break
            if time.monotonic() >= edge_until:
                reason = f"fixed edge deadline at {edge}"
                break
            if a.crate_east and edge == 9 and brain.moved >= 0.62:
                east_frames = east_frames + 1 if east_of_crate(im) else 0
                if east_frames >= 2:
                    brain.index = 13
                    brain.moved = 0.0
                    brain.last = None
                    brain.static = brain.retries = brain.consecutive_waits = 0
                    log("east_crate_corner_verified", samples=east_frames)
                    continue
            if cue.step(im, edge):
                brain.confirm_landmark(crate.from_index, crate.next_index)
                log("crate_turn_verified")
                continue
            if a.aisle_cue and edge in (11, 12):
                aisle_frames = aisle_frames + 1 if east_aisle_seen(im) else 0
                if aisle_frames >= 2:
                    brain.index = 13
                    brain.moved = 0.0
                    brain.last = None
                    brain.static = brain.retries = brain.consecutive_waits = 0
                    log("east_aisle_visual_turn")
                    continue
            if edge > crate.next_index + 1 and crate_rail_seen(im):
                reason = "crate still visible after crossing candidate"
                break
            st = route[edge]
            if a.clear_window and st.exposed:
                state = classify(im)
                danger = hazard(im, st.action, translucent=a.translucent_aware)
                if not gate.ready(state["radar_green"] >= 12 and danger is None, time.monotonic()):
                    log(
                        "crossing_observe",
                        waypoint=edge,
                        hazard=danger,
                        radar=state["radar_green"],
                        cap=round(edge_until - time.monotonic(), 2),
                    )
                    time.sleep(0.09)
                    continue
            act, hold, why = brain.choose(
                None,
                lambda b, im=im, edge=edge, st=st: hazard(
                    im, b, a.pipe_narrow and edge == 3, a.translucent_aware and st.exposed
                ),
            )
            if brain.stop:
                reason = brain.stop
                break
            if not act:
                log(
                    "wait",
                    waypoint=edge,
                    why=why,
                    hazard=hazard(im, st.action, a.pipe_narrow and edge == 3),
                    cap=round(edge_until - time.monotonic(), 2),
                )
                time.sleep(min(0.12, max(0.0, edge_until - time.monotonic())))
                continue
            if edge == 3 and a.pipe_hold != 0.48:
                hold = min(a.pipe_hold, st.goal_s - brain.moved + 0.015)
            hold = min(hold, edge_until - time.monotonic())
            if hold < 0.04:
                reason = f"edge time insufficient {edge}"
                break
            if not pulse(act, hold, why):
                reason = kill.reason or "no input acknowledged"
                break
            time.sleep(a.settle)
            after = obs()
            motion = scene_motion(im, after)
            log("observation", waypoint=edge, motion=round(motion, 4), scene=classify(after)["label"])
            static = static + 1 if edge == brain.index and motion < 0.005 and act != "SOUTH" else 0
            if static >= 5:
                reason = f"no visible movement at {edge}"
                break
            brain.observe(im, after, hold)
            if progress.step(time.monotonic() - run0, classify(after)) is not None:
                reason = "scene candidate pending independent inspection"
                break
        else:
            reason = kill.reason or "trial budget"
    finally:
        kill.trip(reason)
        gov.close()
        log(
            "summary",
            reason=reason,
            last_index=brain.index,
            allowed=gov.stats["allowed"],
            denied=gov.stats["denied"],
            neutral=not bool(adapter.keys_down),
        )


if __name__ == "__main__":
    main()
