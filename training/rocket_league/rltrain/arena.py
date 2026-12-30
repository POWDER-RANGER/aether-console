"""The arena the simulator drives on.

RocketSim brings the floor, ceiling and side walls itself. The rest (back walls, goals, corners,
the curved foot of each wall) comes from collision files. Two sources are supported:

* ``generated``: built here from the published field measurements. Flat corners, a rounded wall foot
  and square goals. Close enough to learn on, not identical to the game.
* a folder you name: the collision files you extracted from your own copy of the game. Exact.

No game file is stored in this repository. The rlgym package installs a set of its own; this module
starts the simulator first, so that set is never loaded.
"""

from __future__ import annotations

import math
import struct
import tempfile
from pathlib import Path

import numpy as np

SIDE = 4096.0
BACK = 5120.0
CORNER = 1152.0
TOP = 2044.0
RAMP = 256.0
POST = 892.755
CROSSBAR = 642.775
NET = 6000.0
RAMP_STEPS = 8
UNITS_PER_METRE = 50.0  # collision files are in physics-engine metres, the field is in game units

_started_with: str | None = None


def _quad(a, b, c, d):
    return [(a, b, c), (a, c, d)]


def _inset(points: list[tuple[float, float]], distance: float) -> list[tuple[float, float]]:
    """Move every edge of a convex, counter-clockwise outline inward and re-intersect them."""
    lines = []
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        length = math.hypot(x1 - x0, y1 - y0)
        nx, ny = -(y1 - y0) / length, (x1 - x0) / length
        lines.append((nx, ny, nx * x0 + ny * y0 + distance))
    out = []
    for i in range(len(points)):
        a0, b0, c0 = lines[i - 1]
        a1, b1, c1 = lines[i]
        det = a0 * b1 - a1 * b0
        out.append(((c0 * b1 - c1 * b0) / det, (a0 * c1 - a1 * c0) / det))
    return out


def build_triangles() -> np.ndarray:
    """All arena triangles as (n, 3, 3), in game units, facing into the field."""
    s, b, c = SIDE, BACK, CORNER
    outline = [(s, -b + c), (s, b - c), (s - c, b), (-s + c, b), (-s, b - c), (-s, -b + c), (-s + c, -b), (s - c, -b)]
    back_edges = {2, 6}

    # Cross-section of a wall: (distance from the wall, height), from floor to ceiling.
    profile = []
    for i in range(RAMP_STEPS + 1):
        angle = math.pi / 2 * i / RAMP_STEPS
        profile.append((RAMP * (1 - math.sin(angle)), RAMP * (1 - math.cos(angle))))
    profile.append((0.0, TOP))
    rings = [(z, _inset(outline, d)) for d, z in profile]

    tris = []
    for (z0, low), (z1, high) in zip(rings, rings[1:]):
        for edge in range(8):
            p0, p1 = low[edge], low[(edge + 1) % 8]
            q0, q1 = high[edge], high[(edge + 1) % 8]
            if edge not in back_edges:
                tris += _quad((*p0, z0), (*p1, z0), (*q1, z1), (*q0, z1))
                continue
            # Back wall: leave the goal mouth open, so stop each side at its post.
            side = math.copysign(1.0, p0[0])
            tris += _quad((*p0, z0), (side * POST, p0[1], z0), (side * POST, q0[1], z1), (*q0, z1))
            tris += _quad((-side * POST, p1[1], z0), (*p1, z0), (*q1, z1), (-side * POST, q1[1], z1))

    for end in (1.0, -1.0):
        y, net = end * BACK, end * NET

        def face(points, end=end):
            # Mirrored end: reverse the winding so the face still points at the field.
            tris.extend(_quad(*(points if end > 0 else points[::-1])))

        face([(POST, y, CROSSBAR), (-POST, y, CROSSBAR), (-POST, y, TOP), (POST, y, TOP)])
        face([(POST, net, 0.0), (-POST, net, 0.0), (-POST, net, CROSSBAR), (POST, net, CROSSBAR)])
        face([(POST, y, 0.0), (POST, net, 0.0), (POST, net, CROSSBAR), (POST, y, CROSSBAR)])
        face([(-POST, net, 0.0), (-POST, y, 0.0), (-POST, y, CROSSBAR), (-POST, net, CROSSBAR)])
        face([(POST, y, CROSSBAR), (POST, net, CROSSBAR), (-POST, net, CROSSBAR), (-POST, y, CROSSBAR)])
        # Close the ends of the rounded wall foot beside each post.
        for side in (1.0, -1.0):
            for (d0, z0), (d1, z1) in zip(profile[:-1], profile[1:-1]):
                points = [
                    (side * POST, y - end * d0, z0),
                    (side * POST, y, z0),
                    (side * POST, y, z1),
                    (side * POST, y - end * d1, z1),
                ]
                tris.extend(_quad(*(points if side * end > 0 else points[::-1])))
    return np.asarray(tris, dtype=np.float32)


def write_collision_file(path: Path, triangles: np.ndarray) -> None:
    """RocketSim's file layout: triangle count, vertex count, indices, vertices."""
    vertices, index = np.unique(triangles.reshape(-1, 3), axis=0, return_inverse=True)
    with path.open("wb") as handle:
        handle.write(struct.pack("<ii", len(triangles), len(vertices)))
        handle.write(index.astype("<i4").tobytes())
        handle.write((vertices / UNITS_PER_METRE).astype("<f4").tobytes())


def start_simulator(source: str = "generated") -> str:
    """Load the arena once per process. Call before any RLGym engine is made."""
    global _started_with
    if _started_with is not None:
        if _started_with != source:
            raise RuntimeError(f"The simulator already runs on '{_started_with}'; start a new process for '{source}'.")
        return source
    import RocketSim

    if source == "generated":
        with tempfile.TemporaryDirectory(prefix="rltrain-arena-") as folder:
            soccar = Path(folder) / "soccar"
            soccar.mkdir()
            write_collision_file(soccar / "mesh_0.cmf", build_triangles())
            RocketSim.init(folder)
    else:
        folder = Path(source).expanduser()
        if not list((folder / "soccar").glob("*.cmf")):
            raise FileNotFoundError(f"No .cmf files in {folder / 'soccar'}. See 'Your own arena files' in the README.")
        RocketSim.init(str(folder))
    _started_with = source
    return source
