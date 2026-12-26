"""Combat perception: immutable, frame-scoped evidence and profile-configured ROI readers.

A missing reader, unmatched template, bad crop or unavailable OCR is unknown, not false.
No calibrated game ROIs or template assets are embedded here.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import numpy as np

from .frame_buffer import Frame
from .readers import Reader
from .world_state import Fact, WorldState


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple, np.ndarray)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    if isinstance(value, np.generic):
        return value.item()
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    raise TypeError("combat facts must be scalar values or containers of scalar values")


@dataclass(frozen=True, slots=True)
class CombatFact:
    value: Any
    confidence: float
    t_mono: float
    source: str
    kind: str
    frame_seq: int | None


@dataclass(frozen=True, slots=True)
class CombatObservation:
    frame_seq: int
    captured_at: float
    facts: Mapping[str, Fact | CombatFact]

    def __post_init__(self) -> None:
        if type(self.frame_seq) is not int or self.frame_seq < 0 or not math.isfinite(self.captured_at):
            raise ValueError("invalid combat frame identity")
        frozen = {}
        for name, f in self.facts.items():
            try:
                frozen[name] = CombatFact(_freeze(f.value), f.confidence, f.t_mono, f.source, f.kind, f.frame_seq)
            except TypeError:
                # Schema-external payload cannot satisfy combat guards.
                continue
        object.__setattr__(self, "facts", MappingProxyType(frozen))

    @classmethod
    def from_world(cls, world: WorldState, frame_seq: int, captured_at: float) -> CombatObservation:
        return cls(frame_seq, captured_at, world.facts)

    def get(self, name: str, now: float, *, max_age_s: float = 0.5, min_confidence: float = 0.85) -> Any | None:
        f = self.facts.get(name)
        if (
            f is None
            or f.kind != "observed"
            or f.frame_seq != self.frame_seq
            or not f.source
            or not all(map(math.isfinite, (now, max_age_s, min_confidence, f.t_mono, f.confidence)))
            or max_age_s < 0
            or not 0 <= min_confidence <= 1
            or not min_confidence <= f.confidence <= 1
            or not 0 <= now - self.captured_at <= max_age_s
            or not self.captured_at - max_age_s <= f.t_mono <= self.captured_at
            or not 0 <= now - f.t_mono <= max_age_s
        ):
            return None
        return f.value


class TemplateMatchReader:
    """Classify an aligned RGB crop against profile templates, rejecting near-ties.

    Both positive and negative labels may be supplied. A miss never means False.
    """

    def __init__(
        self,
        name: str,
        templates: Mapping[str | bool | int, np.ndarray],
        *,
        threshold: float = 0.92,
        min_margin: float = 0.04,
    ) -> None:
        if not templates or not 0 <= threshold <= 1 or not 0 < min_margin <= 1:
            raise ValueError("invalid template matcher configuration")
        self.name, self.threshold, self.margin = name, threshold, min_margin
        self.templates = tuple(
            (label, np.array(template, dtype=np.int16, copy=True)) for label, template in templates.items()
        )
        shape = self.templates[0][1].shape
        if len(shape) != 3 or shape[2] != 3 or not all(shape):
            raise ValueError("templates must be non-empty RGB images")
        if any(t.shape != shape or np.any((t < 0) | (t > 255)) for _, t in self.templates):
            raise ValueError("templates must have a common RGB shape and valid colors")

    def read(self, crop: np.ndarray, t_mono: float, frame_seq: int | None = None) -> Fact | None:
        if crop.shape != self.templates[0][1].shape or crop.dtype != np.uint8:
            return None
        img = crop.astype(np.int16)
        ranked = sorted(
            ((1.0 - float(np.abs(img - t).mean()) / 255.0, value) for value, t in self.templates),
            key=lambda hit: hit[0],
            reverse=True,
        )
        score, label = ranked[0]
        if score < self.threshold or (len(ranked) > 1 and score - ranked[1][0] < self.margin):
            return None
        return Fact(label, score, t_mono, f"combat-template:{self.name}", frame_seq=frame_seq)


class NumericHudReader:
    """Turn a small OCR crop into one requested count (including explicit zero)."""

    def __init__(self, name: str, ocr: Reader, *, field: str) -> None:
        if field not in {"count", "mag", "reserve"}:
            raise ValueError("unknown numeric HUD field")
        self.name, self.ocr, self.field = name, ocr, field

    def read(self, crop: np.ndarray, t_mono: float, frame_seq: int | None = None) -> Fact | None:
        try:
            f = self.ocr.read(crop, t_mono, frame_seq)
        except (OSError, RuntimeError):
            return None
        if f is None or not isinstance(f.value, str):
            return None
        match = re.fullmatch(r"\s*([0-9]{1,4})\s*(?:/\s*([0-9]{1,4})\s*)?", f.value)
        if match is None or (self.field == "count" and match[2] is not None):
            return None
        count = match[2] if self.field == "reserve" else match[1]
        if count is None:
            return None
        return Fact(int(count), f.confidence, f.t_mono, f.source, f.kind, f.frame_seq)


class BossTrackerReader:
    """Measure a compact color/thermal blob as an ROI-local pixel centroid.

    Size and shape limits come from a fixture-calibrated profile. This only localizes a
    visual candidate: identity and line of sight must be verified separately.
    """

    def __init__(
        self,
        name: str,
        rgb: tuple[int, int, int],
        *,
        tol: int = 20,
        min_px: int = 3,
        max_px: int = 100,
        min_fill: float = 0.65,
    ) -> None:
        if not (
            len(rgb) == 3
            and all(0 <= c <= 255 for c in rgb)
            and 0 <= tol <= 255
            and 0 < min_px <= max_px
            and 0.5 <= min_fill <= 1
        ):
            raise ValueError("invalid target tracker configuration")
        self.name, self.rgb = name, np.asarray(rgb, dtype=np.int16)
        self.tol, self.min_px, self.max_px, self.min_fill = tol, min_px, max_px, min_fill

    def read(self, crop: np.ndarray, t_mono: float, frame_seq: int | None = None) -> Fact | None:
        if crop.ndim != 3 or crop.shape[2] != 3 or crop.dtype != np.uint8 or not crop.size:
            return None
        diff = np.abs(crop.astype(np.int16) - self.rgb).max(axis=2)
        y, x = np.nonzero(diff <= self.tol)
        if not self.min_px <= x.size <= self.max_px:
            return None
        density = x.size / ((int(x.max() - x.min()) + 1) * (int(y.max() - y.min()) + 1))
        if density < self.min_fill:
            return None
        confidence = min(density, 1 - float(diff[y, x].mean()) / 255)
        return Fact(
            (float(x.mean()), float(y.mean())), confidence, t_mono, f"combat-blob:{self.name}", frame_seq=frame_seq
        )


@dataclass(frozen=True, slots=True)
class CombatRoi:
    name: str
    box: tuple[int, int, int, int]
    reader: Reader
    absolute_point: bool = False


class CombatPerception:
    """Compose injected readers (including BarReader/OcrReader) at a pinned frame size."""

    def __init__(self, zones: Sequence[CombatRoi], *, width: int, height: int) -> None:
        self.zones, self.width, self.height = tuple(zones), width, height
        if width <= 0 or height <= 0 or len({z.name for z in self.zones}) != len(self.zones):
            raise ValueError("invalid combat perception profile")
        for zone in self.zones:
            x0, y0, x1, y1 = zone.box
            if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
                raise ValueError(f"combat ROI {zone.name!r} out of bounds")

    def observe(self, frame: Frame, world: WorldState | None = None) -> CombatObservation:
        state = WorldState() if world is None else world
        if frame.image.shape != (self.height, self.width, 3) or frame.image.dtype != np.uint8:
            return CombatObservation(frame.seq, frame.t_mono, {})
        current = {}
        for zone in self.zones:
            x0, y0, x1, y1 = zone.box
            fact = zone.reader.read(frame.image[y0:y1, x0:x1], frame.t_mono, frame.seq)
            if fact is None or fact.frame_seq != frame.seq or fact.t_mono != frame.t_mono:
                continue
            if zone.absolute_point:
                if not isinstance(fact.value, tuple) or len(fact.value) != 2:
                    continue
                x, y = fact.value
                if not (0 <= x < x1 - x0 and 0 <= y < y1 - y0):
                    continue
                fact = Fact((x + x0, y + y0), fact.confidence, fact.t_mono, fact.source, fact.kind, fact.frame_seq)
            state.set(zone.name, fact)
            current[zone.name] = fact
        return CombatObservation(frame.seq, frame.t_mono, current)


class HideoBlackoutReader:
    """Distinguish a confirmed HIDEO overlay from black loading/frozen frames.

    Supply an aligned positive glyph template, a profile-specific glyph box,
    and a separate reader that affirmatively recognizes normal combat pixels.
    """

    name = "hideo_blackout"

    def __init__(
        self, glyph: np.ndarray, box: tuple[int, int, int, int], normal: Reader, *, dark_fraction: float = 0.96
    ) -> None:
        x0, y0, x1, y1 = box
        if not (0 < dark_fraction <= 1 and 0 <= x0 < x1 and 0 <= y0 < y1):
            raise ValueError("invalid HIDEO profile")
        if glyph.shape != (y1 - y0, x1 - x0, 3) or not np.any((glyph[:, :, 1].astype(np.int16) - glyph[:, :, 0]) > 25):
            raise ValueError("HIDEO glyph template must include the green cue")
        self.template = TemplateMatchReader("hideo_glyph", {True: glyph}, threshold=0.94)
        self.glyph_mask = (glyph[:, :, 1] >= 45) & ((glyph[:, :, 1].astype(np.int16) - glyph[:, :, 0]) > 25)
        if not self.glyph_mask.any():
            raise ValueError("HIDEO glyph must contain visible green pixels")
        self.box, self.normal, self.dark_fraction = box, normal, dark_fraction

    def read(self, crop: np.ndarray, t_mono: float, frame_seq: int | None = None) -> Fact | None:
        x0, y0, x1, y1 = self.box
        if crop.ndim != 3 or crop.shape[2] != 3 or crop.dtype != np.uint8:
            return None
        h, w, _ = crop.shape
        if y1 > h or x1 > w or (y1 - y0) * (x1 - x0) >= w * h:
            return None
        dark = crop.max(axis=2) < 28
        dark[y0:y1, x0:x1] = True
        visible_glyph = crop[y0:y1, x0:x1]
        green = visible_glyph[:, :, 1].astype(np.int16)
        if dark.mean() >= self.dark_fraction:
            # A black frame by itself is unknown, not an observed HIDEO overlay.
            visible_mask = (green >= 45) & (green - visible_glyph[:, :, 0] > 25)
            if (visible_mask & self.glyph_mask).sum() < 0.8 * (visible_mask | self.glyph_mask).sum():
                return None
            match = self.template.read(visible_glyph, t_mono, frame_seq)
            if match:
                return Fact(True, match.confidence, t_mono, "combat:hideo-glyph", frame_seq=frame_seq)
            return None
        active = self.normal.read(crop, t_mono, frame_seq)
        if active is not None and active.value is True and active.kind == "observed":
            return Fact(False, active.confidence, active.t_mono, active.source, active.kind, active.frame_seq)
        return None
