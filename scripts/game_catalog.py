"""Local game cards; launch references only, never game files or account state.

Every profile is validated on its own. A malformed, duplicate or unsupported profile becomes a
card that cannot launch and says why, instead of hiding the other cards or crashing the library.
"""

import hashlib
import json
import ntpath
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote

import ai_pad as pads
import retro_shelf

PROFILE_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
MAX_HINT_BYTES = 64_000
LAUNCH_TYPES = ("local", "epic", "epic_launcher")
SWITCH = re.compile(r"-[A-Za-z0-9_]{1,40}")
ARGUMENT = re.compile(r"-?[A-Za-z0-9_]{1,40}(=[A-Za-z0-9_.:]{1,60})?")
LIVE_SOURCES = ("rlbot",)
EPIC_EXE = "EpicGamesLauncher.exe"
EPIC_LIBRARY = "com.epicgames.launcher://library"
PACKS_DIR = Path(__file__).resolve().parent.parent / "game-packs"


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
    problem: str | None = None  # why this card cannot launch; shown to the player as-is
    knowledge: Path | None = None  # read-only companion knowledge file, if the profile names one
    references: tuple[Path, ...] = ()  # read-only area reference files (guards, hazards, controls), if named
    window_exe: Path | None = None  # opened through a launcher: the program whose window is docked
    launcher: bool = False  # the launcher itself, not a game
    window_also: tuple[Path, ...] = ()  # other programs of the same game that may own its window
    anti_cheat: bool = False  # hooks stay away from this one, and the AI needs a proven offline start
    offline_switches: tuple[str, ...] = ()  # any one of these in its command line proves an offline start
    starts_offline: bool = False
    live_state: str | None = None  # the live_state source that can read this game while it is offline
    ai_pad: pads.AiPad = pads.DEFAULT  # the AI's virtual controller in this game
    arguments: tuple[str, ...] = ()  # for a game that is a program started with options (the retro shelf)
    get: str | None = None  # a free game that is not here yet: the text on its download button


class ProfileError(ValueError):
    pass


def epic_launch_uri(entry, arguments=()):
    ids = [entry.get(k) for k in ("NamespaceId", "ItemId", "ArtifactId")]
    if not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", x) for x in ids):
        return None
    target = quote(":".join(ids), safe="")
    extra = "".join(f"&arg={quote(argument, safe='')}" for argument in arguments)
    return f"com.epicgames.launcher://apps/{target}?action=launch&silent=true{extra}"


def same_executable(a, b, flavor=os.path):
    """Compare two executable paths the way the host file system does.

    Windows paths are case-insensitive and accept either slash; a plain Path == comparison
    treats ``C:\\Games\\Game.exe`` and ``c:/games/game.exe`` as different programs and the
    console then refuses to attach to the game it launched. ``flavor`` is ``os.path``,
    ``ntpath`` or ``posixpath``.
    """
    if a is None or b is None:
        return False
    a, b = os.fspath(a), os.fspath(b)
    if flavor is ntpath:
        a, b = a.replace("/", "\\"), b.replace("/", "\\")
    return flavor.normcase(flavor.normpath(a)) == flavor.normcase(flavor.normpath(b))


def _text(profile, key, required=True):
    value = profile.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ProfileError(f"'{key}' must be non-empty text")
    return value


def _texts(profile, key):
    value = profile.get(key, [])
    if not isinstance(value, list) or not all(isinstance(text, str) and text for text in value):
        raise ProfileError(f"'{key}' must be a list of text")
    return tuple(value)


def _flag(profile, key, default):
    value = profile.get(key, default)
    if not isinstance(value, bool):
        raise ProfileError(f"'{key}' must be true or false")
    return value


def _relative(value, key):
    """A path that stays inside its base folder on both Windows and POSIX hosts."""
    for flavor in (PureWindowsPath, PurePosixPath):
        p = flavor(value)
        if p.is_absolute() or p.drive or p.anchor or ".." in p.parts:
            raise ProfileError(f"'{key}' must be a relative path inside its folder")
    return Path(*PureWindowsPath(value).parts)


def _pinned_executable(profile):
    """An absolute executable path is accepted only when it is a file whose SHA-256 equals the profile's pinned
    hash (the tested build). The home-relative rule stays the default; this is the narrow exception for an install
    that lives outside the home folder, and a changed or replaced file makes the card unavailable."""
    raw = _text(profile, "executable_absolute")
    pin = _text(profile, "sha256").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", pin):
        raise ProfileError("'sha256' must be 64 hex digits")
    path = Path(raw)
    if not path.is_absolute():
        raise ProfileError("'executable_absolute' must be an absolute path")
    if not path.is_file():
        return path, False
    with path.open("rb") as f:
        return path, hashlib.file_digest(f, "sha256").hexdigest() == pin


def _hint(profiles, name):
    path = profiles / _relative(name, "hints")
    try:
        raw = path.read_bytes()
        if len(raw) > MAX_HINT_BYTES:
            return None
        hint = json.loads(raw.decode("utf-8-sig")).get("hint")
    except (OSError, ValueError, AttributeError):
        return None
    return hint if isinstance(hint, str) and hint.strip() else None


def epic_launcher_exe():
    """The Epic Games Launcher that Windows opens com.epicgames.launcher:// links with, or None."""
    try:
        import winreg

        command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, r"com.epicgames.launcher\shell\open\command")
    except (ImportError, OSError):
        return None
    return launcher_from_command(command)


def launcher_from_command(command):
    match = re.match(r'\s*(?:"([^"]+)"|(.+?\.exe)(?=\s|$))', command or "", re.IGNORECASE)
    path = Path(match.group(1) or match.group(2)) if match else None
    known = path and path.is_absolute() and path.name.casefold() == EPIC_EXE.casefold() and path.is_file()
    return path if known else None


def _epic_v2_installed(local_data):
    """The launcher Epic previewed in October 2026 keeps its installs here: one JSON object per change, last one wins.

    An unfinished update is kept: the game's own file decides whether it is installed, and Epic finishes the update.
    """
    latest = {}
    try:
        text = (local_data / "com.epicgames.eglv2" / "installations.jsonl").read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return {}
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:  # a line still being written
            continue
        if isinstance(row, dict) and isinstance(row.get("installationId"), str):
            latest[row["installationId"]] = row
    return {
        row["artifactId"]: {
            "InstallLocation": row["dir"],
            "NamespaceId": row.get("namespace"),
            "ItemId": row.get("itemId"),
            "ArtifactId": row["artifactId"],
        }
        for row in latest.values()
        if not row.get("deleted")
        and not row.get("parentInstallationId")  # an add-on
        and isinstance(row.get("artifactId"), str)
        and isinstance(row.get("dir"), str)
    }


def _epic_entry(raw):
    """One install record, from LauncherInstalled.dat or a Manifests/*.item file. None when it is not a game."""
    if not isinstance(raw, dict):
        return None
    if raw.get("bIsIncompleteInstall") or raw.get("bIsApplication") is False:
        return None
    name = raw.get("AppName")
    if not isinstance(name, str) or not name or name.casefold() in {"epicgameslauncher", "unrealengine"}:
        return None
    entry = dict(raw)
    if not entry.get("NamespaceId") and isinstance(raw.get("CatalogNamespace"), str):
        entry["NamespaceId"] = raw["CatalogNamespace"]
    if not entry.get("ItemId") and isinstance(raw.get("CatalogItemId"), str):
        entry["ItemId"] = raw["CatalogItemId"]
    title = raw.get("DisplayName")
    if isinstance(title, str) and title.strip():
        entry["DisplayName"] = title.strip()
    return name, entry


def _read_installed_dat(path, installed):
    try:
        entries = json.loads(path.read_text(encoding="utf-8-sig")).get("InstallationList", [])
    except (OSError, ValueError, TypeError, AttributeError):
        return
    if not isinstance(entries, list):
        return
    for raw in entries:
        parsed = _epic_entry(raw)
        if parsed:
            installed[parsed[0]] = parsed[1]


def _read_epic_manifests(folder, installed):
    try:
        files = sorted(folder.glob("*.item"))
    except OSError:
        return
    for path in files:
        try:
            raw = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        parsed = _epic_entry(raw)
        if parsed:
            installed[parsed[0]] = {**installed.get(parsed[0], {}), **parsed[1]}


def _epic_installed(program_data, local_data=None):
    installed = {}
    _read_installed_dat(program_data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat", installed)
    data = program_data / "Epic/EpicGamesLauncher/Data"
    _read_installed_dat(data / "LauncherInstalled.dat", installed)
    _read_epic_manifests(data / "Manifests", installed)
    if local_data:
        installed.update(_epic_v2_installed(local_data))
    return installed


def _epic_slug(name):
    slug = re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")[:48]
    return slug or "game"


def _claimed_epic_apps(profiles):
    claimed = set()
    for profile in profiles:
        if isinstance(profile, dict) and isinstance(profile.get("epic_app"), str):
            claimed.add(profile["epic_app"])
    return claimed


def _auto_epic_cards(epic, profiles, epic_exe, seen):
    """Games Epic has installed that no hand-made profile already names. Profiles are left as they are."""
    claimed = _claimed_epic_apps(profiles)
    cards = []
    for app, entry in sorted(epic.items()):
        if app in claimed:
            continue
        folder = Path(entry.get("InstallLocation") or "")
        launch = entry.get("LaunchExecutable")
        check = folder / launch if isinstance(launch, str) and launch and not Path(launch).is_absolute() else None
        ready = bool(check and folder.is_absolute() and check.is_file())
        uri = epic_launch_uri(entry) if ready else None
        ident = f"epic_{_epic_slug(app)}"
        if ident in seen:
            ident = f"{ident}_{_epic_slug(str(entry.get('ItemId') or 'alt'))}"[:64]
        if ident in seen or not PROFILE_ID.fullmatch(ident):
            continue
        title = entry.get("DisplayName") if isinstance(entry.get("DisplayName"), str) else app
        problem = None
        if not ready:
            problem = "Epic lists this install, but its program file is not there yet"
        elif uri is None:
            problem = "Launcher entry is missing its launch ids"
        seen.add(ident)
        cards.append(
            GameCard(
                ident,
                title,
                "Epic Games",
                bool(ready and uri),
                "Online: you play. Starts through its launcher, then docks in the Æther viewport",
                uri,
                problem=problem,
                window_exe=check if ready else None,
                anti_cheat=True,
            )
        )
    return cards


def _knowledge(packs, profile):
    if not profile.get("knowledge"):
        return None
    path = packs / _relative(_text(profile, "knowledge"), "knowledge")
    return path if path.is_file() else None


MAX_REFERENCES = 8


def _references(packs, profile):
    """Pack-relative area reference files; a missing file is skipped like a missing knowledge file."""
    names = profile.get("references")
    if names is None:
        return ()
    if not isinstance(names, list) or len(names) > MAX_REFERENCES:
        raise ProfileError(f"'references' must be a list of at most {MAX_REFERENCES} paths")
    found = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ProfileError("'references' entries must be non-empty text")
        path = packs / _relative(name, "references")
        if path.is_file() and path not in found:
            found.append(path)
    return tuple(found)


def _card(profile, profiles, home, epic, packs, epic_exe=None):
    identity = profile["id"], profile["title"], profile["shelf"]
    launch = profile.get("launch")
    if launch == "epic":
        app, check = _text(profile, "epic_app"), _relative(_text(profile, "install_check"), "install_check")
        entry = epic.get(app, {})
        also = tuple(_relative(name, "window_also") for name in _texts(profile, "window_also"))
        switches = _texts(profile, "offline_switches")
        if not all(SWITCH.fullmatch(switch) for switch in switches):
            raise ProfileError("'offline_switches' may only hold plain launch switches such as -name")
        extra = _texts(profile, "offline_args")
        if not all(ARGUMENT.fullmatch(argument) for argument in extra):
            raise ProfileError("'offline_args' may only hold plain arguments such as Name=value")
        live = _text(profile, "live_state", required=False)
        if live not in (None, *LIVE_SOURCES):
            raise ProfileError(f"'live_state' must be one of {', '.join(LIVE_SOURCES)}")
        offline = _flag(profile, "starts_offline", False)
        if offline and not switches:
            raise ProfileError("'starts_offline' needs 'offline_switches'")
        folder = Path(entry.get("InstallLocation") or "")
        ready = folder.is_absolute() and (folder / check).is_file()
        uri = epic_launch_uri(entry, (*switches, *extra) if offline else ()) if ready else None
        problem = None if not ready or uri else "Launcher entry is missing its launch ids"
        return GameCard(
            *identity,
            ready and uri is not None,
            "Offline: the AI player can take over"
            if offline
            else "Online: you play. Starts through its launcher, then docks in the Æther viewport",
            uri,
            problem=problem,
            window_exe=folder / check if ready else None,
            window_also=tuple(folder / name for name in also) if ready else (),
            anti_cheat=_flag(profile, "anti_cheat", True),  # unless the profile says otherwise
            offline_switches=switches,
            starts_offline=offline,
            live_state=live,
        )
    if launch == "epic_launcher":
        return GameCard(
            *identity,
            epic_exe is not None,
            "Store, library, updates and sign-in, docked in the Æther viewport",
            EPIC_LIBRARY if epic_exe else None,
            window_exe=epic_exe,
            launcher=True,
        )
    if launch == "local":
        if profile.get("executable_absolute"):
            executable, ready = _pinned_executable(profile)
        else:
            executable = home / _relative(_text(profile, "executable"), "executable")
            ready = executable.is_file()
        window_title = _text(profile, "window_title")
        hint = _hint(profiles, profile["hints"]) if profile.get("hints") else None
        try:
            pad = pads.from_profile(profile.get("ai_pad"))
        except ValueError as err:
            raise ProfileError(str(err)) from err
        return GameCard(
            *identity,
            ready,
            "Opens in the Æther viewport" if ready else "Install not found or not the tested build",
            executable=executable,
            window_title=window_title,
            hint=hint,
            knowledge=_knowledge(packs, profile),
            references=_references(packs, profile),
            ai_pad=pad,
        )
    raise ProfileError(f"launch type {launch!r} is not supported (expected one of {', '.join(LAUNCH_TYPES)})")


def _unsupported(index, profile, reason, seen):
    profile = profile if isinstance(profile, dict) else {}
    ident = profile.get("id")
    ident = ident if isinstance(ident, str) and PROFILE_ID.fullmatch(ident) and ident not in seen else None
    title = profile.get("title") if isinstance(profile.get("title"), str) and profile["title"].strip() else None
    shelf = profile.get("shelf") if isinstance(profile.get("shelf"), str) and profile["shelf"].strip() else None
    return GameCard(
        ident or f"invalid-{index}",
        title or f"Unnamed profile {index + 1}",
        shelf or "Needs attention",
        False,
        "Profile cannot be launched",
        problem=f"Profile problem: {reason}",
    )


def retro_cards(root=None):
    """The Retro arcade shelf and the player's own cartridges. Listing them downloads and starts nothing."""
    ready = retro_shelf.emulator_ready()
    python, also = retro_shelf.python_for_games()
    missing = "The free Game Boy emulator (PyBoy) is not installed yet"

    def card(ident, title, shelf, about, arguments, have, get=None):
        return GameCard(
            ident,
            title,
            shelf,
            have and ready,
            about,
            executable=python if have and ready else None,
            window_title=retro_shelf.window_title(title),
            problem=None if ready else missing,
            arguments=(str(retro_shelf.PLAYER), *arguments),
            window_also=also,
            get=get if ready else None,
        )

    cards = []
    for game in retro_shelf.load().values():
        have = retro_shelf.installed(game, root)
        about = f"{game['about']} By {game['author']}, {game['license']}."
        get = None if have else f"Get it free ({max(1, game['rom']['size'] // 1024)} KB)"
        ident = f"retro-{game['id']}"
        cards.append(card(ident, game["title"], retro_shelf.SHELF, about, ("--game", game["id"]), have, get))
    for path in retro_shelf.own_cartridges(root):
        ident = retro_shelf.own_id(path)
        about = "Your own file. Twists and your own codes work on it."
        cards.append(card(ident, path.stem, retro_shelf.OWN_SHELF, about, ("--own", ident), True))
    return tuple(cards)


def local_catalog(profile_dir=None, home=None, program_data=None, packs_dir=None, local_data=None, epic_exe=None):
    """Load supported title data separately from the workbench UI.

    Naming program_data keeps this PC's own Epic records and registration out, unless they are passed too.
    """
    profiles = Path(profile_dir or Path(__file__).parent)
    home = Path(home or Path.home())
    data = Path(program_data or os.environ.get("ProgramData", r"C:\ProgramData"))
    packs = Path(packs_dir or PACKS_DIR)
    local = json.loads((profiles / "installed-game-profiles.json").read_text(encoding="utf-8-sig"))
    if not isinstance(local, list):
        raise ValueError("installed-game-profiles.json must contain a list of profiles")
    if profile_dir is None:  # machine-local extras (for example a hash-pinned install outside the home folder)
        extra = Path(os.environ.get("LOCALAPPDATA", "")) / "AetherGameCompanion" / "installed-game-profiles.local.json"
        try:
            more = json.loads(extra.read_text(encoding="utf-8-sig"))
            local = local + (more if isinstance(more, list) else [])
        except (OSError, ValueError):
            pass
    if program_data is None:
        local_data = local_data or os.environ.get("LOCALAPPDATA")
        epic_exe = epic_exe or epic_launcher_exe()
    epic = _epic_installed(data, Path(local_data) if local_data else None)
    cards, seen = [], set()
    for index, profile in enumerate(local):
        try:
            if not isinstance(profile, dict):
                raise ProfileError("entry must be an object")
            ident = _text(profile, "id")
            if not PROFILE_ID.fullmatch(ident):
                raise ProfileError("'id' must be 1-64 lowercase letters, digits, '_' or '-'")
            _text(profile, "title")
            _text(profile, "shelf")
            if ident in seen:
                raise ProfileError(f"duplicate id {ident!r}; only the first profile with it is used")
            card = _card(profile, profiles, home, epic, packs, epic_exe)
        except ProfileError as err:
            card = _unsupported(index, profile, err, seen)
        seen.add(card.id)
        cards.append(card)
    cards.extend(_auto_epic_cards(epic, local, epic_exe, seen))
    return tuple(cards)
