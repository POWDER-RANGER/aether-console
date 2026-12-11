"""Start points for brain comparisons: pure planning plus the glue to the live save tooling.

A start point is where a run begins: "new" (a fresh new game), "current" (wherever the game is now, nothing is done)
or "save:<name>" (one file in the game's SavedGames folder, loaded through the pause menu).

Planning is PURE and READ-ONLY: list_start_points() lists the save files newest first (the order the game lists them,
modification time) and never writes, renames or deletes anything. Only apply_start() sends keys, and it does so only by
calling save_ops_live.load_save / save_ops_live.new_game, which own the armed input session, the focus guard and the
screen checks. Neither function was executed live in the workflow that wrote this module: every start path is
UNVERIFIED end to end (see engineering/SAVE-OPS.md and engineering/BRAIN-HARNESS.md).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import save_ops as so  # noqa: E402

KINDS = ("new", "current", "save")


@dataclass(frozen=True)
class StartPoint:
    """kind: new | current | save. For a save: name (file name), row (index in the load list at listing time, 0 =
    newest), mtime and size from the file system, protected (one of the owner's own saves: it may be LOADED, never
    overwritten; this module never writes anything)."""

    kind: str
    name: str | None = None
    row: int | None = None
    mtime: float | None = None
    size: int | None = None
    protected: bool = False

    @property
    def spec(self) -> str:
        """The string form accepted by parse_start(): "new", "current" or "save:<name>"."""
        return f"save:{self.name}" if self.kind == "save" else self.kind

    @property
    def label(self) -> str:
        """A file-name safe label for tables and run folders."""
        raw = self.spec.replace(":", "-").replace(" ", "_")
        return "".join(c if c.isalnum() or c in "-_." else "_" for c in raw)


@dataclass
class StartResult:
    ok: bool
    spec: str
    why: str = ""
    hwnd: int | None = None  # the window handle to use afterwards (a new game relaunches the game: a new handle)
    seconds: float = 0.0
    detail: dict = field(default_factory=dict)


def parse_start(text: str) -> StartPoint:
    """ "new" | "current" | "save:<name>" -> StartPoint (row/mtime unknown until listed). ValueError on anything else."""
    t = (text or "").strip()
    if t == "new":
        return StartPoint("new")
    if t == "current":
        return StartPoint("current")
    if t.startswith("save:"):
        name = t[len("save:") :].strip()
        if not name:
            raise ValueError("start 'save:' needs a save name")
        return StartPoint("save", name=name, protected=so.is_protected(name))
    raise ValueError(f"unknown start {text!r}: use new, current or save:<name>")


def list_start_points(savedgames_dir=None, *, include_new=True, include_current=False, limit=None) -> list[StartPoint]:
    """Every start point available: the saves newest first (read-only listing), then "new" (and "current" if asked).
    savedgames_dir=None means no save listing (only new/current). A missing or unreadable folder lists no saves.
    limit keeps only the newest `limit` saves."""
    out: list[StartPoint] = []
    if savedgames_dir is not None and Path(savedgames_dir).is_dir():
        try:
            rows = so.list_saves(savedgames_dir)
        except OSError:
            rows = []
        for i, (name, mtime, size) in enumerate(rows):
            if limit is not None and i >= limit:
                break
            out.append(StartPoint("save", name, i, mtime, size, so.is_protected(name)))
    if include_new:
        out.append(StartPoint("new"))
    if include_current:
        out.append(StartPoint("current"))
    return out


def plan_start(spec, savedgames_dir=None) -> list:
    """The planned save_ops Steps for a start point (nothing is sent). "current" -> []. A save needs the folder so the
    row can be found NOW (rows shift whenever a save is written: never cache them). Raises so.SaveNotFound for a
    missing save, so.SaveOpsError for a row past the visible list, ValueError for a bad spec."""
    sp = spec if isinstance(spec, StartPoint) else parse_start(spec)
    if sp.kind == "current":
        return []
    if sp.kind == "new":
        return so.plan_new_game()
    if savedgames_dir is None:
        raise ValueError("a save start needs the SavedGames folder to find its row")
    return so.plan_load(so.row_for(sp.name, savedgames_dir))


def default_savedir():
    """The stock install's SavedGames folder (via save_ops_live), or None when that module cannot be imported."""
    try:
        import save_ops_live as sol

        return sol.saved_games_dir()
    except Exception:  # noqa: BLE001 - optional glue: Windows-only imports may be missing
        return None


def apply_start(spec, h, *, savedir=None, loader=None, new_game=None, budget_s=60.0, allow_close=False) -> StartResult:
    """LIVE. Bring the game to the start point and return the (possibly new) window handle. Never raises.

    "current" does nothing. "save:<name>" calls save_ops_live.load_save(h, name); "new" calls save_ops_live.new_game(h)
    (a relaunch: the result carries the NEW handle). `loader` and `new_game` replace those two calls (tests, or another
    start mechanism). A "new" start KILLS the running game (unsaved progress is lost), so it is refused unless
    allow_close=True (the person said the game may be closed): without it the result is ok=False with why
    "BLOCKED: ..." and nothing is called or sent. save_ops_live is imported only for the callable that is missing and
    needed by the start kind; when that import fails the result is ok=False with why "BLOCKED: ..." and nothing is
    sent. The save files are never modified by this function (loading does not write; the live driver also snapshots
    the protected files around any save it makes, which this module never does)."""
    import time

    t0 = time.monotonic()
    try:
        sp = spec if isinstance(spec, StartPoint) else parse_start(spec)
    except ValueError as e:
        return StartResult(False, str(spec), f"bad start: {e}")
    if sp.kind == "current":
        return StartResult(True, sp.spec, "current: nothing done", h, 0.0)
    if sp.kind == "new" and not allow_close:
        return StartResult(
            False,
            sp.spec,
            "BLOCKED: a new game relaunches the game and discards unsaved progress; pass allow_close=True (--allow-close)",
            h,
            0.0,
        )
    try:
        if sp.kind == "new" and new_game is None:
            import save_ops_live as sol

            new_game = sol.new_game
        elif sp.kind == "save" and loader is None:
            import save_ops_live as sol

            loader = sol.load_save
    except Exception as e:  # noqa: BLE001
        return StartResult(False, sp.spec, f"BLOCKED: save_ops_live not available ({type(e).__name__}: {str(e)[:120]})")
    try:
        if sp.kind == "new":
            r = new_game(h, allow_close=True)
            hwnd = getattr(r, "hwnd", None) or h
        else:
            d = savedir if savedir is not None else default_savedir()
            if d is not None:
                try:
                    so.row_for(sp.name, d)  # fail early and loudly, before any key, when the file is not there
                except so.SaveNotFound:
                    return StartResult(False, sp.spec, "no such save file", h, time.monotonic() - t0)
                except OSError as e:
                    return StartResult(False, sp.spec, f"cannot list saves: {e}", h, time.monotonic() - t0)
            r = loader(h, sp.name, savedir=d, budget_s=budget_s) if d is not None else loader(h, sp.name)
            hwnd = h
        ok = bool(getattr(r, "ok", False))
        return StartResult(
            ok,
            sp.spec,
            str(getattr(r, "why", "") or ("ok" if ok else "failed")),
            hwnd,
            round(time.monotonic() - t0, 1),
            {"stage": getattr(r, "stage", None)},
        )
    except Exception as e:  # noqa: BLE001 - the live driver is the only thing that may fail here
        return StartResult(False, sp.spec, f"start raised {type(e).__name__}: {str(e)[:200]}", h, time.monotonic() - t0)


__all__ = [
    "KINDS",
    "StartPoint",
    "StartResult",
    "apply_start",
    "default_savedir",
    "list_start_points",
    "parse_start",
    "plan_start",
]
