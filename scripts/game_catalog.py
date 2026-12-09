"""Local game cards; launch references only, never game files or account state."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from urllib.parse import quote


@dataclass(frozen=True)
class GameCard:
    id: str
    title: str
    platform: str
    installed: bool
    description: str
    launch_uri: str | None = None
    executable: Path | None = None
    window_title: str | None = None
    hint: str | None = None


def epic_launch_uri(entry):
    ids = [entry.get(k) for k in ("NamespaceId", "ItemId", "ArtifactId")]
    if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", x) for x in ids):
        return None
    target = quote(":".join(ids), safe="")
    return f"com.epicgames.launcher://apps/{target}?action=launch&silent=true"


def local_catalog(profile_dir=None, home=None, program_data=None):
    """Load supported title data separately from the workbench UI."""
    profiles = Path(profile_dir or Path(__file__).parent)
    home = Path(home or Path.home())
    data = Path(program_data or os.environ.get("ProgramData", r"C:\ProgramData"))
    local = json.loads((profiles / "installed-game-profiles.json").read_text(encoding="utf-8-sig"))
    installed = {}
    try:
        manifest = data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
        entries = json.loads(manifest.read_text(encoding="utf-8-sig")).get("InstallationList", [])
        for entry in entries:
            name = entry.get("AppName")
            if isinstance(name, str):
                installed[name] = entry
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    cards = []
    for p in local:
        identity = p["id"], p["title"], p["shelf"]
        if p["launch"] == "epic":
            entry = installed.get(p["epic_app"], {})
            folder = Path(entry.get("InstallLocation") or "")
            ready = folder.is_absolute() and (folder / p["install_check"]).is_file()
            cards.append(GameCard(*identity, ready, "Opens through the launcher; viewport not verified",
                                  epic_launch_uri(entry) if ready else None))
        elif p["launch"] == "local":
            executable = home / p["executable"]
            hint = None
            if p.get("hints"):
                try:
                    hint = json.loads((profiles / p["hints"]).read_text(encoding="utf-8-sig")).get("hint")
                except (OSError, ValueError, AttributeError):
                    pass
            cards.append(GameCard(*identity, executable.is_file(), "Opens in the Æther viewport",
                                  executable=executable, window_title=p.get("window_title"), hint=hint))
    return tuple(cards)
