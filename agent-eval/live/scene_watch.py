"""Screen-only scene classifier for the dock trials (independent of any brain).

Reads one game frame and returns plain numbers plus a coarse label. It never sends input. The labels are
deliberately conservative: a run counts as a clear only when the game shows a different playable scene after
the dock, and that claim is checked again by a person (or the reviewer) against the recording.

Labels
  continue   GAME OVER screen with CONTINUE selected
  dock_spawn the verified dock spawn view
  alert      red alert on the radar
  evasion    the yellow-olive EVASION timer in place of the radar after an alert: guards are still hunting
             (olive radar-crop pixels, colour measured live 2026-12-10; the real radar is cyan-green)
  codec      a Codec call: the radar crop is almost all portrait/panel green (2256 of 3640 px on the opening call;
             473-539 on real Dock radar frames). Calibrated on one recorded call: LIVE-UNVERIFIED for others.
  no_radar   game picture without the radar (cutscene, elevator ride, menus)
  black      near-black screen (load, fade)
  play       ordinary play with a radar
"""

import numpy as np
from mgs_scene_retry import continue_selected, dock_spawn

EVASION_OLIVE = 450  # olive pixels in the radar crop that make it the EVASION timer
CODEC_GREEN = 2100  # radar-crop green above which the frame is a Codec call; the green-lit dock room reads up to ~1800 (live 2026-12-10), the opening call 2256


def radar_stats(im):
    a = np.asarray(im.resize((320, 240)).convert("RGB")).astype(np.int16)[16:68, 234:304]
    r, g, b = np.moveaxis(a, 2, 0)
    green = int(np.count_nonzero((g - r > 8) & (g - b > 4) & (g > 26)))  # same radar test as dock_spawn
    red = int(np.count_nonzero((r > 85) & (r > 2 * g + 25) & (r > 2 * b + 25)))
    olive = int(np.count_nonzero((r >= 30) & (g >= 45) & (b <= 40) & (g - b >= 30) & (abs(r - g) <= 35)))
    return green, red, olive


def metrics(im):
    small = np.asarray(im.resize((160, 120)).convert("RGB")).astype(np.int16)
    green, red, olive = radar_stats(im)
    lum = small.mean(axis=2)
    return {
        "mean": round(float(lum.mean()), 1),
        "spread": int(lum.max() - lum.min()),
        "radar_green": green,
        "radar_red": red,
        "radar_olive": olive,
        # share of pale, low-saturation pixels in the play area: snow/sky outdoors, near zero on the dark dock
        "pale": round(
            float(np.mean((lum[10:110] > 150) & (small[10:110].max(axis=2) - small[10:110].min(axis=2) < 40))), 3
        ),
    }


def classify(im):
    m = metrics(im)
    if m["spread"] < 22:
        label = "black"
    elif continue_selected(im):
        label = "continue"
    elif m["radar_red"] > 80:
        label = "alert"
    elif m["radar_olive"] > EVASION_OLIVE:
        label = "evasion"
    elif m["radar_green"] > CODEC_GREEN:
        label = "codec"
    elif dock_spawn(im):
        label = "dock_spawn"
    elif m["radar_green"] < 12:
        label = "no_radar"
    else:
        label = "play"
    m["label"] = label
    return m


class Progress:
    """Turns a stream of labels into the run outcome. A clear needs: dock spawn seen, then a no-radar or black
    stretch of at least `ride_s` without a Game Over (the elevator ride and the scene change), then `play_s` of
    play with a radar whose picture differs from the dock (pale outdoor pixels or a sustained brightness shift)."""

    def __init__(self, ride_s=4.0, play_s=3.0):
        self.ride_s, self.play_s = ride_s, play_s
        self.spawned = False
        self.no_radar_since = None
        self.rode = False
        self.new_scene_since = None
        self.cleared_at = None
        self.dock_mean = []
        self.events = []

    def step(self, t, m):
        lab = m["label"]
        if lab == "dock_spawn":
            if not self.spawned:
                self.events.append((t, "spawn"))
            self.spawned = True
            self.rode = False
            self.dock_mean.append(m["mean"])
        if not self.spawned:
            return None
        if lab in ("no_radar", "black"):
            if self.no_radar_since is None:
                self.no_radar_since = t
            if t - self.no_radar_since >= self.ride_s and not self.rode:
                self.rode = True
                self.events.append((t, "scene_break"))
        else:
            self.no_radar_since = None
        if lab in ("continue", "alert", "evasion"):
            self.rode = False
            self.new_scene_since = None
        if self.rode and lab == "play":
            base = float(np.median(self.dock_mean)) if self.dock_mean else 40.0
            different = m["pale"] >= 0.05 or abs(m["mean"] - base) >= 25
            if different:
                if self.new_scene_since is None:
                    self.new_scene_since = t
                if t - self.new_scene_since >= self.play_s and self.cleared_at is None:
                    self.cleared_at = t
                    self.events.append((t, "new_scene_candidate"))
            else:
                self.new_scene_since = None
        else:
            self.new_scene_since = None
        return self.cleared_at
