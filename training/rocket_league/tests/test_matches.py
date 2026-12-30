import dataclasses
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from rltrain.env import OBS_SIZE, make_env
from rltrain.matches import CUT, ENDED, Matches
from rltrain.settings import load_stage

OPTIONS = {"arena": "generated", "ticks": 8, "workers": 2, "matches_per_worker": 3, "seed": 5}


def drive(stage, steps, **changes):
    matches = Matches(stage, **{**OPTIONS, **changes})
    random, rows, seen = np.random.default_rng(0), [], [matches.obs]
    try:
        for _ in range(steps):
            rows.append(matches.step(random.integers(0, 90, matches.rows)))
            seen.append(matches.obs)
    finally:
        matches.close()
    return rows, seen


def test_the_same_seed_plays_the_same_matches():
    first, second = drive(load_stage("play"), 40), drive(load_stage("play"), 40)
    assert np.array_equal(first[1], second[1])
    assert all(np.array_equal(a["reward"], b["reward"]) for a, b in zip(first[0], second[0]))
    assert first[1][0].shape == (2 * 3 * 2, OBS_SIZE)


def test_matches_differ_from_each_other():
    seen = drive(load_stage("touch"), 1)[1][0]
    assert len(np.unique(seen, axis=0)) == len(seen)


def test_out_of_time_is_told_apart_from_a_finished_match():
    stage = load_stage("touch")
    rows, _ = drive(dataclasses.replace(stage, episode_seconds=1.0), 16)
    cut = [r for r in rows if (r["over"] == CUT).any()]
    assert len(cut) == 1 and cut[0]["last_obs"].shape == (6, OBS_SIZE)
    quick = dataclasses.replace(stage, end_on_touch=True, start_distance=401.0, episode_seconds=60.0)
    rows, _ = drive(quick, 300)
    ended = sum((r["over"] == ENDED).sum() for r in rows)
    assert ended > 0 and ended == sum(r["touches"] for r in rows)


def test_a_failure_inside_a_simulator_is_reported():
    broken = dataclasses.replace(load_stage("touch"), rewards={"no_such_reward": 1.0})
    with pytest.raises(RuntimeError, match="no_such_reward"):
        Matches(broken, **OPTIONS)


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX kill")
def test_simulators_end_when_the_main_process_is_killed():
    code = (
        "import sys,time\n"
        "from rltrain.matches import Matches\nfrom rltrain.settings import load_stage\n"
        "if __name__ == '__main__':\n"
        f"    m = Matches(load_stage('touch'), **{OPTIONS!r})\n"
        "    print(*[p.pid for p in m.processes], flush=True)\n    time.sleep(60)\n"
    )
    home = Path(__file__).resolve().parent.parent
    script = subprocess.Popen(
        [sys.executable, "-c", code], cwd=home, env={**os.environ, "PYTHONPATH": str(home)}, stdout=subprocess.PIPE
    )
    pids = [int(p) for p in script.stdout.readline().split()]
    script.send_signal(signal.SIGKILL)
    script.wait()
    assert len(pids) == 2
    deadline = time.monotonic() + 15
    while any(Path(f"/proc/{p}/cmdline").exists() and Path(f"/proc/{p}/cmdline").read_bytes() for p in pids):
        assert time.monotonic() < deadline, "a simulator outlived its parent"
        time.sleep(0.2)


def test_both_lessons_show_the_bot_the_same_number_of_things():
    for name in ("touch", "play"):
        env = make_env(load_stage(name), seed=1)
        assert {v.shape for v in env.reset().values()} == {(OBS_SIZE,)}


def test_the_bot_is_told_where_the_ball_is_from_its_own_seat():
    env = make_env(load_stage("play"), seed=1)
    env.reset()
    state = env.state
    state.ball.position = np.array([1000.0, 0.0, 17.0])
    state.ball.linear_velocity = np.array([0.0, 230.0, 0.0])
    blue, orange = state.cars["blue-0"].physics, state.cars["orange-0"].physics
    for car, spot, yaw in ((blue, [0, 0, 17], 0.0), (orange, [1000, 2000, 17], -np.pi / 2)):
        car.position, car.linear_velocity = np.array(spot, dtype=np.float32), np.zeros(3)
        car.euler_angles = np.array([0.0, yaw, 0.0])
    state._inverted_ball = state.cars["orange-0"]._inverted_physics = None  # read before the change, so kept
    seen = env.obs_builder.build_obs(["blue-0", "orange-0"], state, {})
    # Both cars look straight at the ball. Blue faces +x with its goal to the left (+y); orange already faces its goal.
    assert np.allclose(seen["blue-0"][-10:-6], [1, 0, 0, 1000 / 6000], atol=1e-3)
    assert np.allclose(seen["blue-0"][-6:-3], [0, 0.1, 0], atol=1e-3)
    assert np.allclose(seen["orange-0"][-10:-6], [1, 0, 0, 2000 / 6000], atol=1e-3)
    assert seen["blue-0"][-2] > 0.95 and seen["orange-0"][-3] > 0.95
