"""E-11 measurement core against a synthetic 30 fps game on a fake clock.

Synthetic fixtures only: no captured game frames, no pad, no Windows."""

from __future__ import annotations

import numpy as np
import pytest

from aether.press_effect import TrialResult, measure_press_effect, reduce_frame, summarize_trials


class FakeGame:
    """Renders a new frame every 1/fps s. After a press, the frame drawn `lag_frames` frames later
    shows the effect (a bright block). `flicker` adds a frame-to-frame background change."""

    def __init__(self, fps=30.0, lag_frames=1, ignore_presses=0, flicker=0.0, effect=200, grab_cost_s=0.0005):
        self.t = 0.0
        self.fps, self.lag, self.ignore, self.flicker, self.effect = fps, lag_frames, ignore_presses, flicker, effect
        self.grab_cost = grab_cost_s
        self.press_times: list[float] = []
        self.releases = 0
        self.effect_from: int | None = None  # first frame index that shows the effect

    def clock(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s

    def frame_index(self) -> int:
        return int(self.t * self.fps)

    def press(self) -> None:
        self.press_times.append(self.t)
        if len(self.press_times) > self.ignore and self.effect_from is None:
            self.effect_from = self.frame_index() + self.lag

    def release(self) -> None:
        self.releases += 1

    def grab(self):
        self.t += self.grab_cost
        i = self.frame_index()
        img = np.zeros((40, 64, 3), dtype=np.uint8)
        if self.flicker:
            img[:, :32] = int(self.flicker) if i % 2 else 0  # half the screen alternates every frame
        if self.effect_from is not None and i >= self.effect_from:
            img[10:30, 40:60] = self.effect
        return img

    def first_effect_time(self) -> float:
        return self.effect_from / self.fps


def run(game: FakeGame, **kw) -> TrialResult:
    return measure_press_effect(game.grab, game.press, game.release, clock=game.clock, sleep=game.sleep, **kw)


def test_landed_latency_tracks_the_game_frame_not_the_poll_rate() -> None:
    game = FakeGame(fps=30.0, lag_frames=1)
    r = run(game)
    assert r.outcome == "landed" and r.attempts == 1
    expected = (game.first_effect_time() - game.press_times[0]) * 1000
    assert expected <= r.latency_ms <= expected + 2.0  # within one poll + grab of the frame that changed
    assert 0 < r.latency_ms <= 2 * 1000 / 30 + 2  # never more than the lag frame plus the partial frame
    assert r.duplicate_reads > r.new_frames  # polled faster than 30 fps: most reads repeat a frame
    assert game.releases == 1


def test_no_effect_releases_retries_and_reports() -> None:
    game = FakeGame(ignore_presses=10)
    r = run(game, retries=2, timeout_s=0.2)
    assert r.outcome == "no_effect" and r.attempts == 3
    assert r.latency_ms is None and r.attempt_latencies_ms == [None, None, None]
    assert game.releases == 3 and len(game.press_times) == 3


def test_effect_on_retry_is_counted_as_second_attempt() -> None:
    game = FakeGame(ignore_presses=1)
    r = run(game, retries=1, timeout_s=0.2)
    assert r.outcome == "landed" and r.attempts == 2
    assert r.attempt_latencies_ms[0] is None and r.attempt_latencies_ms[1] == r.latency_ms
    assert game.releases == 2


def test_background_flicker_raises_the_threshold_and_is_not_mistaken_for_the_effect() -> None:
    game = FakeGame(flicker=40, ignore_presses=10)
    r = run(game, timeout_s=0.2, retries=0)
    assert r.baseline_noise > 6.0 and r.threshold == pytest.approx(r.baseline_noise * 3.0)
    assert r.outcome == "no_effect"
    loud = FakeGame(flicker=10, effect=255)
    landed = run(loud, timeout_s=0.3)
    assert landed.outcome == "landed"


def test_roi_limits_what_counts_as_a_change() -> None:
    game = FakeGame(flicker=60)
    outside = run(game, roi=(0.0, 0.0, 0.5, 1.0), timeout_s=0.2, retries=0)  # left half: flicker only
    assert outside.outcome == "no_effect"
    inside = run(FakeGame(flicker=60), roi=(0.6, 0.2, 0.95, 0.8), timeout_s=0.3)  # the effect block only
    assert inside.outcome == "landed" and inside.baseline_noise == 0.0
    with pytest.raises(ValueError):
        reduce_frame(np.zeros((4, 4, 3)), (0.5, 0.0, 0.2, 1.0))


def test_stop_releases_to_neutral_and_reports_stopped() -> None:
    game = FakeGame(ignore_presses=10)
    calls = {"n": 0}

    def stopped() -> bool:
        calls["n"] += 1
        return game.press_times != [] and game.t - game.press_times[0] > 0.05

    r = run(game, stopped=stopped, timeout_s=1.0)
    assert r.outcome == "stopped" and game.releases == 1


def test_summary_counts_outcomes_and_duplicate_share() -> None:
    trials = [
        run(FakeGame()),
        run(FakeGame(ignore_presses=1)),
        run(FakeGame(ignore_presses=9), retries=0, timeout_s=0.1),
    ]
    s = summarize_trials(trials)
    assert (s["trials"], s["landed"], s["landed_first_attempt"], s["no_effect"]) == (3, 2, 1, 1)
    assert s["latency_ms"]["count"] == 2 and 0 < s["duplicate_read_share"] < 1
