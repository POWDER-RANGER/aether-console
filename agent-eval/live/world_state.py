"""World state: guards, inventory, weapon and ammo, doors, floor items, stance and status flags. Pure data + geometry.

This module holds only frozen dataclasses and small pure helpers. It never reads memory, a clock, a file or a key;
`world_reader.WorldReader` fills it from read-only telemetry and skills receive it as `Context.world`.

Conventions (shared with the whole live package):
  * Position units: int16 x, y, z in world units; x and z are horizontal, y is height.
  * Screen axes: UP = -z, DOWN = +z, LEFT = -x, RIGHT = +x.
  * Yaw units: int16, 4096 per full turn. yaw 0 = facing +z, yaw 1024 = facing +x (measured, see engineering notes).
    So yaw grows clockwise when drawn with +z up and +x right.
  * Bearings and angle differences are DEGREES with the same zero: 0 deg = +z, 90 deg = +x. A bearing is in [0, 360),
    an angle difference is in (-180, 180].
  * A "point" passed to dist2d / bearing_deg is (x, z) or (x, y, z); a 3-tuple uses indices 0 and 2.

Evidence: nothing in this file is a claim about the live game. Which memory fields feed which attribute, and their
labels, are in game-packs/mgs1/world-profile.json and engineering/WORLD-STATE-DESIGN.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

YAW_TURN = 4096  # int16 yaw units per full turn

WEAPON_NAMES = ("SOCOM", "FAMAS", "Grenade", "Nikita", "Stinger", "Claymore", "C4", "Stun", "Chaff", "PSG1")
ITEM_NAMES = (
    "Cigs",
    "Scope",
    "BoxA",
    "BoxB",
    "BoxC",
    "NVG",
    "ThermG",
    "GasMask",
    "BodyArmor",
    "Ketchup",
    "Stealth",
    "Bandana",
    "Camera",
    "Ration",
    "Medicine",
    "Diazepam",
    "PalKey",
    "Card",
    "TimerBomb",
    "MineDet",
    "Disk",
    "Rope",
    "Handkerchief",
    "Suppressor",
)
STANCE_NAMES = {0: "stand", 1: "crouch", 2: "prone"}
ALERT_MODE_NAMES = {0: "clear", 1: "jamming", 2: "evasion", 3: "alert"}
# Player status word bits (decompilation enum). Only 0x1, 0x10 and 0x800 were seen live; the rest are UNVERIFIED.
STATUS_BITS = {
    0x1: "first_person",
    0x10: "moving",
    0x20: "squat",
    0x40: "ground",
    0x800: "attacking",
    0x10000: "caution",
}
FLOOR_ITEM_TYPES = {0: "item", 1: "weapon", 2: "ammo"}


# -- geometry ------------------------------------------------------------------------------------------------------------
def _xz(p):
    if p is None:
        return None
    n = len(p)
    if n == 2:
        a, b = p
    elif n >= 3:
        a, b = p[0], p[2]
    else:
        return None
    if a is None or b is None:
        return None
    return float(a), float(b)


def dist2d(a, b) -> float | None:
    """Horizontal distance between two points ((x, z) or (x, y, z)); None if either is missing."""
    pa, pb = _xz(a), _xz(b)
    if pa is None or pb is None:
        return None
    return math.hypot(pb[0] - pa[0], pb[1] - pa[1])


def bearing_deg(a, b) -> float | None:
    """Bearing in degrees [0, 360) from point a to point b: 0 = +z, 90 = +x. None if a point is missing or a == b."""
    pa, pb = _xz(a), _xz(b)
    if pa is None or pb is None:
        return None
    dx, dz = pb[0] - pa[0], pb[1] - pa[1]
    if dx == 0 and dz == 0:
        return None
    return math.degrees(math.atan2(dx, dz)) % 360.0


def angle_diff_deg(a, b) -> float | None:
    """Signed difference a - b wrapped into (-180, 180]. None if an argument is None."""
    if a is None or b is None:
        return None
    d = (a - b + 180.0) % 360.0 - 180.0
    return 180.0 if d == -180.0 else d


def yaw_to_deg(yaw) -> float | None:
    """int16 yaw (4096 per turn) -> degrees in [0, 360), same zero as bearing_deg."""
    return None if yaw is None else (yaw % YAW_TURN) * 360.0 / YAW_TURN


def deg_to_yaw(deg) -> int | None:
    return None if deg is None else int(round((deg % 360.0) * YAW_TURN / 360.0)) % YAW_TURN


def facing_error_deg(player_yaw, bearing) -> float | None:
    """How far the target is from straight ahead, in degrees (-180, 180]. player_yaw in int16 units, bearing in
    degrees. Positive = the target lies clockwise of the facing (towards +x when facing +z): the player should turn
    in the direction in which yaw increases. 0 = dead ahead, 180 = directly behind. None if either is None."""
    if player_yaw is None or bearing is None:
        return None
    return angle_diff_deg(bearing, yaw_to_deg(player_yaw))


def status_flags(status) -> tuple[str, ...]:
    """Names of the known bits set in a player status word (unknown bits are ignored)."""
    if not isinstance(status, int):
        return ()
    return tuple(n for bit, n in STATUS_BITS.items() if status & bit)


# -- data ----------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Enemy:
    """One guard-like actor. `id` is the actor's address (changes on every stage load; not stable across stages).
    dist/bearing are measured from the player on the horizontal plane (world units / degrees, see module doc).
    life is None unless the guard's life read validated (DECOMPILATION-ONLY layout, UNVERIFIED).
    kind: "guard" (the main guard family) or "zako" (a second family, offsets UNVERIFIED). source: source file name."""

    id: int = 0
    x: int | None = None
    y: int | None = None
    z: int | None = None
    yaw: int | None = None
    alert: int | None = None
    life: int | None = None
    dist: float | None = None
    bearing: float | None = None
    kind: str = "guard"
    source: str = ""
    # extras read straight from the actor, for cross-checks and live promotion of the offsets
    sn_dis: int | None = None
    sn_dir: int | None = None
    act_status: int | None = None
    vision_len: int | None = None

    @property
    def pos(self):
        return None if self.x is None or self.z is None else (self.x, self.y, self.z)

    @property
    def alerted(self) -> bool:
        """True when the guard's own alert counter is above zero (a counter 0..255; 255 = fully alerted)."""
        return bool(self.alert)


@dataclass(frozen=True)
class Door:
    """One door actor. state/area_mask/g_param/proc_hash are raw; card_level is only known if the profile's
    door_card_levels table has an entry (the level check lives in the stage script, not in the door)."""

    id: int = 0
    x: int | None = None
    y: int | None = None
    z: int | None = None
    state: int | None = None
    area_mask: int | None = None
    g_param: int | None = None
    proc_hash: int | None = None
    card_level: int | None = None
    dist: float | None = None
    source: str = ""


@dataclass(frozen=True)
class FloorItem:
    """One pickup lying on the floor. type 0 = item, 1 = weapon, 2 = ammo; item_id indexes ITEM_NAMES (type 0) or
    WEAPON_NAMES (types 1 and 2); num = quantity."""

    id: int = 0
    x: int | None = None
    y: int | None = None
    z: int | None = None
    state: int | None = None
    type: int | None = None
    item_id: int | None = None
    num: int | None = None
    name: str = ""
    dist: float | None = None
    source: str = ""


@dataclass(frozen=True)
class Inventory:
    """What the player carries. weapon/item are names (None = nothing equipped), ammo is the TOTAL for the equipped
    weapon (-1 in memory = not owned; that case is None here). magazine and mag_capacity are only filled while the
    first weapon is equipped (the only weapon whose magazine address was seen live). items maps owned item name ->
    count (count >= 1); items_zero lists names read as exactly 0 (owned-or-empty is UNVERIFIED). card_level is the
    keycard level (0 = none). stance is 0 stand / 1 crouch / 2 prone. status is the raw player status word."""

    weapon: str | None = None
    ammo: int | None = None
    magazine: int | None = None
    mag_capacity: int | None = None
    item: str | None = None
    items: dict = field(default_factory=dict)
    card_level: int | None = None
    stance: int | None = None
    status: int | None = None
    # extras
    weapon_id: int | None = None
    item_id: int | None = None
    ammo_all: dict = field(default_factory=dict)
    ammo_max: int | None = None
    items_zero: tuple = ()

    @property
    def spare(self) -> int | None:
        """Rounds outside the magazine (total includes the loaded rounds), or None when unknown."""
        if self.ammo is None or self.magazine is None:
            return None
        return max(0, self.ammo - self.magazine)

    @property
    def stance_name(self) -> str | None:
        return STANCE_NAMES.get(self.stance)

    @property
    def flags(self) -> tuple[str, ...]:
        return status_flags(self.status)

    def owns(self, name: str) -> bool:
        return name in self.items or name in self.ammo_all

    def count(self, name: str) -> int:
        return int(self.items.get(name, 0))


@dataclass(frozen=True)
class WorldState:
    """One read of the world. Every field may be None/empty when its memory was unreadable or failed validation.
    player_xyz is (x, y, z); player_yaw is int16 units; alert is the global alert mode (0 clear, 1 jamming,
    2 evasion, 3 alert); o2 is oxygen (about 1024 when full). enemies/doors/items are tuples sorted by distance."""

    t: float = 0.0
    stage: str | None = None
    player_xyz: tuple | None = None
    player_yaw: int | None = None
    life: int | None = None
    max_life: int | None = None
    alert: int | None = None
    o2: int | None = None
    inventory: Inventory | None = None
    enemies: tuple = ()
    doors: tuple = ()
    items: tuple = ()

    @property
    def readable(self) -> bool:
        """False when nothing at all could be read (process gone, wrong build)."""
        return any(v is not None for v in (self.stage, self.player_xyz, self.life, self.alert))

    @property
    def player_xz(self):
        p = self.player_xyz
        return None if p is None else (p[0], p[2])

    @property
    def alert_name(self) -> str:
        return ALERT_MODE_NAMES.get(self.alert, "unknown")

    def guards(self, kinds=("guard", "zako")) -> tuple:
        return tuple(e for e in self.enemies if e.kind in kinds)

    def nearest_enemy(self, max_dist: float | None = None, kinds=("guard", "zako")):
        """Nearest enemy with a known distance (optionally within max_dist), else None."""
        best = None
        for e in self.enemies:
            if e.kind not in kinds or e.dist is None:
                continue
            if max_dist is not None and e.dist > max_dist:
                continue
            if best is None or e.dist < best.dist:
                best = e
        return best

    def enemy_by_id(self, eid: int):
        for e in self.enemies:
            if e.id == eid:
                return e
        return None

    def facing_error(self, enemy: Enemy) -> float | None:
        """Degrees the enemy is off the player's heading (see facing_error_deg)."""
        return facing_error_deg(self.player_yaw, enemy.bearing)


def enemy_facing_error_deg(enemy: Enemy, player_xyz) -> float | None:
    """How far the player is from the centre of the enemy's view cone, in degrees (-180, 180]. The decompilation's
    vision half-angle is 45 deg (UNVERIFIED): |error| < 45 means the player is inside the cone's angle. Range, line of
    sight and the other vision gates are NOT checked here."""
    if enemy.yaw is None or enemy.x is None or enemy.z is None:
        return None
    to_player = bearing_deg((enemy.x, enemy.z), _xz(player_xyz))
    if to_player is None:
        return None
    return angle_diff_deg(to_player, yaw_to_deg(enemy.yaw))


def sort_by_dist(items) -> tuple:
    """Tuple of objects with a `dist` attribute, nearest first, unknown distances last."""
    return tuple(sorted(items, key=lambda o: (o.dist is None, o.dist if o.dist is not None else 0.0, o.id)))
