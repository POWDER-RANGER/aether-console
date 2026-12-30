"""Per-game input profiles: which keys (or which virtual pad) carry the companion's frames to one game.

A Game Pack ships ``input-profile.json`` (schema ``aether.input_profile.v1``): the output ``adapter`` the game is
known to read (``kbm``, ``x360`` or ``ds4``) and, for the keyboard, one entry per control target with the key and its
evidence label. The console used to send a one-key map (DPAD_RIGHT -> Right arrow, which does not move the player
character in the 2000 PC port) or the generic action-game DEFAULT_KBM_MAP; both are replaced by the profile.

Nothing here sends input: this module only validates the file and builds a ``KbmMapping``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .intent import BUTTONS
from .kbm import KbmMapping

SCHEMA = "aether.input_profile.v1"
ADAPTERS = ("kbm", "x360", "ds4")
LABELS = ("VERIFIED_MSI", "DOCUMENTED", "HEARD", "INFERRED", "UNVERIFIED")
MAX_BYTES = 32_000


@dataclass(frozen=True)
class Binding:
    target: str
    key: str
    label: str
    note: str = ""


@dataclass(frozen=True)
class InputProfile:
    game: str
    adapter: str
    bindings: tuple[Binding, ...]
    threshold: float = 0.5
    path: str = ""

    def kbm_mapping(self) -> KbmMapping:
        return KbmMapping.from_dict({b.target: b.key for b in self.bindings}, threshold=self.threshold)

    def unmapped_buttons(self) -> tuple[str, ...]:
        mapped = {b.target for b in self.bindings}
        return tuple(b for b in BUTTONS if b not in mapped and b != "GUIDE")

    def tested(self) -> int:
        return sum(b.label == "VERIFIED_MSI" for b in self.bindings)


def load_input_profile(path: str | Path) -> InputProfile:
    raw = Path(path).read_bytes()
    if len(raw) > MAX_BYTES:
        raise ValueError("input profile is too large")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise ValueError(f"input profile needs schema {SCHEMA!r}")
    game = data.get("game")
    if not isinstance(game, str) or not game.strip():
        raise ValueError("input profile needs a 'game' id")
    adapter = data.get("adapter")
    if adapter not in ADAPTERS:
        raise ValueError(f"'adapter' must be one of {list(ADAPTERS)}, not {adapter!r}")
    threshold = data.get("threshold", 0.5)
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
        raise ValueError("'threshold' must be a number")
    keyboard = data.get("keyboard") or {}
    if not isinstance(keyboard, dict):
        raise ValueError("'keyboard' must map control targets to keys")
    if adapter == "kbm" and not keyboard:
        raise ValueError("a keyboard profile needs at least one binding")
    bindings = []
    for target, entry in keyboard.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("key"), str):
            raise ValueError(f"{target}: each binding is an object with a 'key'")
        label = entry.get("label")
        if label not in LABELS:
            raise ValueError(f"{target}: label must be one of {list(LABELS)}, not {label!r}")
        note = entry.get("note", "")
        bindings.append(
            Binding(str(target).upper(), entry["key"].upper(), label, note if isinstance(note, str) else "")
        )
    profile = InputProfile(game.strip(), adapter, tuple(bindings), float(threshold), str(path))
    if bindings:
        profile.kbm_mapping()  # raises ValueError on an unknown target, key or a blocked key
    return profile
