"""Structured observation replay. Emits proposals only, with no output adapter."""

import json
from math import isfinite
from pathlib import Path

from mgs_scene_retry import Stable
from radar_policy import Observation, Proposal, RadarPolicy


class DockStart:
    def __init__(self, start, reset_seconds, policy):
        if not isfinite(start) or not isfinite(reset_seconds) or reset_seconds <= 0:
            raise ValueError("invalid reset interval")
        self.reset_deadline = start + reset_seconds
        self.policy = policy
        self.spawn = Stable()
        self.retry = Stable()
        self.continued = False
        self.started = False
        self.last_frame = -1
        self.last_capture = float("-inf")
        self.last_now = start
        self.stopped = None

    def step_image(self, image, row):
        from scene_watch import classify

        return self.step(dict(row, scene=classify(image)["label"]))

    def step(self, row):
        now, captured = row["now"], row["captured"]
        if self.stopped:
            return Proposal(None, 0, self.stopped)
        reason = None
        if not isfinite(now) or now < self.last_now:
            reason = "invalid monotonic time"
        elif any(row[k] is not True for k in ("armed", "foreground", "profile_verified")):
            reason = "authorization or profile lost"
        elif not self.started and now >= self.reset_deadline:
            reason = "reset deadline expired"
        if reason:
            self.stopped = reason
            return Proposal(None, 0, reason)
        self.last_now = now
        fresh = row["frame"] > self.last_frame and captured > self.last_capture and 0 <= now - captured <= 0.25
        if not self.started and captured - self.last_capture > 0.25:
            self.spawn.check(False)
            self.retry.check(False)
        if fresh:
            self.last_frame, self.last_capture = row["frame"], captured
        scene = row["scene"] if fresh else "stale"
        if not self.started:
            if self.retry.check(scene == "continue") and not self.continued:
                self.continued = True
                return Proposal("CONTINUE", min(0.1, self.reset_deadline - now), "verified selected continue")
            if not self.spawn.check(scene == "dock_spawn"):
                return Proposal(None, 0, "awaiting verified spawn")
            self.started = True
        position = row.get("position") if fresh else None
        obs = Observation(position, row.get("confidence", 0), scene if fresh else "play", frozenset(row["blocked"]))
        return self.policy.choose(obs, now=now)


def replay(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        header = json.loads(next(stream))
        run = DockStart(header["start"], header["reset_seconds"], RadarPolicy(header["waypoints"]))
        for line in stream:
            row = json.loads(line)
            started = run.started
            proposal = run.step(row)
            print(json.dumps(dict(t=row["now"], spawn_confirmed=run.started and not started, proposal=vars(proposal))))
