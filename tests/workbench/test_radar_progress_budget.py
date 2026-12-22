"""SYNTHETIC policy regressions; proposals only, no input device."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "agent-eval" / "live"))
from radar_policy import Observation, RadarPolicy  # noqa: E402


def obs(x, *, blocked=False):
    return Observation((x, 0), 0.9, "play", frozenset({"DPAD_RIGHT"} if blocked else ()))


def test_oscillation_does_not_restore_stall_count():
    policy = RadarPolicy([(20, 0)], max_stalls=3)
    for t, x in enumerate([0, 1, 0, 1]):
        assert policy.choose(obs(x), now=t / 10).action == "DPAD_RIGHT"
    assert policy.choose(obs(0), now=0.4).reason == "no verified progress"
    assert policy.choose(obs(10), now=0.5).action is None


def test_dropout_cannot_reset_elapsed_progress_budget():
    policy = RadarPolicy([(20, 0)], max_stalls=100, wait_seconds=10, max_stall_seconds=1)
    assert policy.choose(obs(0), now=0).action
    assert policy.choose(Observation(None, 0, "play"), now=0.4).action is None
    assert policy.choose(obs(0), now=0.8).action
    result = policy.choose(obs(0), now=1)
    assert result.action is None and "elapsed budget exhausted" in result.reason


def test_new_best_progress_renews_only_progress_budget():
    policy = RadarPolicy([(20, 0)], max_stalls=100, max_stall_seconds=1)
    assert policy.choose(obs(0), now=0).action
    assert policy.choose(obs(1), now=0.9).action
    assert policy.choose(obs(0), now=1.1).action
    assert policy.choose(obs(1), now=1.8).action
    assert policy.choose(obs(1), now=1.9).action is None


def test_wait_deadline_still_expires_despite_incremental_progress():
    policy = RadarPolicy([(20, 0)], wait_seconds=1, max_stall_seconds=5)
    assert policy.choose(obs(0, blocked=True), now=0).action is None
    assert policy.choose(obs(1), now=0.5).action
    assert policy.choose(obs(2), now=0.9).action
    assert policy.choose(obs(3), now=1).reason == "edge deadline expired"


@pytest.mark.parametrize("invalid", [-1, float("nan"), float("inf")])
def test_invalid_clock_latches_stop(invalid):
    policy = RadarPolicy([(20, 0)])
    assert policy.choose(obs(0), now=0).action
    assert policy.choose(obs(1), now=invalid).reason == "invalid monotonic time"
    assert policy.choose(obs(2), now=1).action is None
