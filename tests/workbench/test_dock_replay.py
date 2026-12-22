"""SYNTHETIC replay through the trial CLI. No hardware or gameplay."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

TRIALS = Path(__file__).resolve().parents[2] / "agent-eval/live/trials.py"


def frame(t, scene="dock_spawn", **overrides):
    return dict(
        dict(
            now=t,
            captured=t,
            frame=round(t * 1000),
            scene=scene,
            armed=True,
            foreground=True,
            profile_verified=True,
            position=[0, 0],
            confidence=1,
            blocked=[],
        ),
        **overrides,
    )


def run(tmp_path, rows):
    header = dict(start=0, reset_seconds=5, waypoints=[[10, 0], [20, 0]])
    path = tmp_path / "observations.jsonl"
    path.write_text("\n".join(json.dumps(row) for row in [header, *rows]))
    result = subprocess.run(
        [sys.executable, str(TRIALS), "--replay", str(path)], capture_output=True, text=True, check=True
    )
    return [json.loads(line) for line in result.stdout.splitlines()]


def test_spawn_and_single_retry(tmp_path):
    events = run(
        tmp_path,
        [
            frame(0, "play"),
            frame(0.1, "continue"),
            frame(0.2, "continue"),
            frame(0.3, "continue"),
            frame(0.4),
            frame(0.45, frame=400, captured=0.4),
            frame(0.5),
            frame(0.6),
        ],
    )
    assert [e["proposal"]["action"] for e in events] == [None, None, "CONTINUE", None, None, None, None, "DPAD_RIGHT"]
    assert [e["t"] for e in events if e["spawn_confirmed"]] == [0.6]


@pytest.mark.parametrize("gate", ["armed", "foreground", "profile_verified"])
def test_loss_latches(tmp_path, gate):
    events = run(tmp_path, [frame(0), frame(0.1, **{gate: False}), frame(0.2), frame(0.3)])
    assert all(e["proposal"]["action"] is None for e in events)


def test_no_guessed_reset_or_late_spawn(tmp_path):
    events = run(tmp_path, [frame(0, "play"), frame(4.9), frame(5), frame(5.1)])
    assert events[-1]["proposal"]["reason"] == "reset deadline expired"
    assert all(e["proposal"]["action"] is None for e in events)


def test_wait_release_without_progress_does_not_renew(tmp_path):
    events = run(
        tmp_path,
        [
            frame(0),
            frame(0.1, blocked=["DPAD_RIGHT"]),
            frame(1, captured=0.4),
            frame(2.4),
            frame(2.45, position=None),
            frame(2.5),
            frame(3),
        ],
    )
    proposals = [e["proposal"] for e in events]
    assert proposals[2]["reason"] == "localization unavailable"
    assert proposals[3]["action"] == "DPAD_RIGHT" and proposals[3]["seconds"] == pytest.approx(0.1)
    assert proposals[4]["seconds"] == pytest.approx(0.05)
    assert proposals[5] == proposals[6] == dict(action=None, seconds=0, reason="edge deadline expired")


def test_verified_waypoint_allows_new_budget(tmp_path):
    events = run(
        tmp_path,
        [
            frame(0),
            frame(0.1, position=None),
            frame(2.4, position=[10, 0], blocked=["DPAD_RIGHT"]),
            frame(2.6, position=[10, 0]),
        ],
    )
    assert events[-1]["proposal"]["action"] == "DPAD_RIGHT"


def test_distinct_visual_spawn_frames():
    from PIL import Image, ImageDraw

    sys.path[:0] = [str(TRIALS.parent), str(TRIALS.parent.parent)]
    from dock_replay import DockStart
    from radar_policy import RadarPolicy

    image = Image.new("RGB", (320, 240), (42, 42, 42))
    draw = ImageDraw.Draw(image)
    draw.rectangle((254, 112, 298, 163), fill=(5, 5, 5))
    draw.rectangle((235, 20, 245, 30), fill=(0, 120, 0))
    state = DockStart(0, 5, RadarPolicy([(10, 0)]))
    assert state.step_image(image, frame(0)).action is None
    assert state.step_image(image, frame(1)).action is None
    assert state.step_image(image, frame(1.1)).action == "DPAD_RIGHT"
