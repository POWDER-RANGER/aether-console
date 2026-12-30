"""The retro shelf: free games whose authors allow downloading and sharing, plus the player's own cartridges.

The repository holds only game-packs/retro/shelf.json: names, authors, licences, a pinned source and the cheats.
No game file is committed. "Get it free" on a card downloads that one file, checks its size and SHA-256, and keeps
it in the player's own data folder. Nothing is downloaded, opened or started unless the player presses a button.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

PACK = Path(__file__).resolve().parent.parent / "game-packs" / "retro" / "shelf.json"
PLAYER = Path(__file__).resolve().parent / "retro_play.py"
SHELF = "Retro arcade"
OWN_SHELF = "My own cartridges"
MAX_ROM = 8 * 1024 * 1024  # the largest Game Boy cartridge
REQUEST = "retro-request.json"
TITLE = "Æther Retro | {}"  # the console finds the game window by this exact title


def home() -> Path:
    """Where games, saves and run records live. Never inside the repository."""
    base = os.environ.get("AETHER_RETRO_HOME")
    if base:
        return Path(base)
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "share") / "AetherGameCompanion" / "retro"


def load(pack=PACK) -> dict[str, dict]:
    games = json.loads(Path(pack).read_text(encoding="utf-8"))["games"]
    return {game["id"]: game for game in games}


def window_title(name: str) -> str:
    return TITLE.format(name)


def rom_path(game: dict, root=None) -> Path:
    return Path(root or home()) / "games" / game["rom"]["file"]


def matches(game: dict, data: bytes) -> bool:
    return len(data) == game["rom"]["size"] and hashlib.sha256(data).hexdigest() == game["rom"]["sha256"]


def installed(game: dict, root=None) -> bool:
    """Only the exact tested file counts: the cheats are addresses inside that build."""
    try:
        return matches(game, rom_path(game, root).read_bytes())
    except OSError:
        return False


def fetch(game: dict, root=None, opener=urllib.request.urlopen) -> Path:
    """Download one shelf game after the player asked for it. A file that is not the tested one is not kept."""
    url = game["rom"]["url"]
    if not url.startswith("https://"):
        raise ValueError("the shelf only downloads over https")
    with opener(url, timeout=20) as reply:
        data = reply.read(game["rom"]["size"] + 1)
    if not matches(game, data):
        raise ValueError(f"{game['title']}: the download is not the tested file, so it was not kept")
    path = rom_path(game, root)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_bytes(data)
    part.replace(path)
    return path


def own_cartridges(root=None) -> list[Path]:
    """Files the player put in the "my cartridges" folder: twists and their own codes work on them too."""
    folder = Path(root or home()) / "my cartridges"
    try:
        files = sorted(p for p in folder.iterdir() if p.suffix.lower() in (".gb", ".gbc") and p.is_file())
    except OSError:
        return []
    return [p for p in files if p.stat().st_size <= MAX_ROM]


def own_id(path: Path) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")[:40] or "cartridge"
    return f"own-{slug}-{hashlib.sha256(path.name.encode()).hexdigest()[:6]}"


def python_for_games() -> tuple[Path, tuple[Path, ...]]:
    """(the Python to start, every path its process may report). A Windows venv python hands over to the base one."""
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")
    start = windowed if windowed.is_file() else exe
    base = Path(getattr(sys, "_base_executable", None) or sys.executable)
    return start, tuple(dict.fromkeys((start, base.with_name(start.name), base)))


def emulator_ready() -> bool:
    from importlib.util import find_spec

    return find_spec("pyboy") is not None and find_spec("sdl2") is not None


def ask(action: str, root=None) -> None:
    """The console passes a gesture on to the running retro game: "ai" switches the AI player, "stop" stops it."""
    path = Path(root or home()) / REQUEST
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps({"action": action, "at": time.time()}), encoding="utf-8")
    part.replace(path)


def take_request(root=None) -> str | None:
    """The gesture the console passed on, once. A request older than two seconds is thrown away."""
    path = Path(root or home()) / REQUEST
    try:
        request = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
        return request["action"] if 0 <= time.time() - request["at"] < 2 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
