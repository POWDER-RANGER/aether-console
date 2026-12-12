"""READ-ONLY world probe: prints one decoded world line per second (guards nearest first, inventory, weapon and ammo).

    python world_probe.py                    # find the game window by title, read once a second until Ctrl+C
    python world_probe.py --pid 1234 --count 30
    python world_probe.py --json --log <evidence-dir>/probe/run1.jsonl
    python world_probe.py --actors           # one census of every actor source file name, then exit

This tool only reads. It opens the process through memtap.ProcessReader (PROCESS_QUERY_INFORMATION | PROCESS_VM_READ,
no write right is even requested), wraps it in world_reader.ReadOnlyReader, and never sends a key or mouse event, never
focuses a window and never starts or stops a process. Run it beside the game while a human or a runner plays, to promote
the UNVERIFIED fields in game-packs/mgs1/world-profile.json (see engineering/WORLD-STATE-DESIGN.md for the experiments).

A log file may be written with --log, but never inside the repository (captures stay outside it).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import time
from pathlib import Path

_LIVE = str(Path(__file__).resolve().parent)
if _LIVE not in sys.path:
    sys.path.insert(0, _LIVE)

from world_reader import DEFAULT_PROFILE, WorldReader, open_for_pid  # noqa: E402
from world_state import STANCE_NAMES, WorldState, facing_error_deg  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
RAW_MAX = 0x1000


def _f(v, spec="{}", none="-"):
    return none if v is None else spec.format(v)


def format_guard(e, player_yaw=None) -> str:
    err = facing_error_deg(player_yaw, e.bearing)
    parts = [
        f"{e.kind[0]}{e.id & 0xFFFFFF:06x}",
        f"d={_f(e.dist, '{:.0f}')}",
        f"brg={_f(e.bearing, '{:.0f}')}",
        f"err={_f(err, '{:+.0f}')}",
        f"alert={_f(e.alert)}",
        f"hp={_f(e.life)}",
        f"y={_f(e.y)}",
    ]
    return "[" + " ".join(parts) + "]"


def format_line(ws: WorldState, report=None, max_guards: int = 6) -> str:
    """One text line for a WorldState (pure; unit-tested). Guards are in the order given (nearest first)."""
    if not ws.readable:
        return f"t={ws.t:.1f} UNREADABLE (process gone, wrong build, or no read access)"
    inv = ws.inventory
    p = ws.player_xyz
    head = [
        f"t={ws.t:.1f}",
        _f(ws.stage),
        "pos=" + ("-" if p is None else f"({p[0]},{p[1]},{p[2]})"),
        f"yaw={_f(ws.player_yaw)}",
        f"hp={_f(ws.life)}/{_f(ws.max_life)}",
        f"alert={ws.alert_name}",
        f"o2={_f(ws.o2)}",
    ]
    if inv is not None:
        head.append(f"stance={STANCE_NAMES.get(inv.stance, '-')}")
        head.append(f"st={_f(inv.status, '{:#x}')}" + (f"({','.join(inv.flags)})" if inv.flags else ""))
        mag = "" if inv.magazine is None else f" mag={inv.magazine}/{_f(inv.mag_capacity)}"
        head.append(f"| wpn={_f(inv.weapon)} ammo={_f(inv.ammo)}{mag} item={_f(inv.item)} card={_f(inv.card_level)}")
        owned = ",".join(f"{k}:{v}" for k, v in inv.items.items())
        head.append(f"| items={owned or '-'}")
    gs = [format_guard(e, ws.player_yaw) for e in ws.enemies[:max_guards]]
    more = len(ws.enemies) - len(gs)
    head.append(f"| guards({len(ws.enemies)})=" + (" ".join(gs) or "-") + (f" +{more}" if more > 0 else ""))
    head.append(f"| doors={len(ws.doors)} items={len(ws.items)}")
    if report is not None:
        head.append(f"| {report.ms:.1f}ms nodes={report.nodes} bad={report.bad_pointers}")
    return " ".join(head)


def census_lines(report) -> list[str]:
    """Actor source-file census of the last read, most common first (to see which actor families a stage has)."""
    return [f"{n:4d}  {name}" for name, n in report.by_file.most_common()]


def _to_jsonable(ws: WorldState, report, raw_hex=None):
    d = dataclasses.asdict(ws)
    d["report"] = {
        "ms": round(report.ms, 2),
        "nodes": report.nodes,
        "cycles": report.cycles,
        "bad_pointers": report.bad_pointers,
        "bad_names": report.bad_names,
        "cap_hits": report.cap_hits,
        "torn": report.torn,
        "field_failures": dict(report.field_failures),
    }
    if raw_hex is not None:
        d["raw_nearest_guard_hex"] = raw_hex
    return d


def _check_log_path(path: str) -> Path:
    p = Path(path).resolve()
    if p == REPO_ROOT or REPO_ROOT in p.parents:
        raise SystemExit(f"refusing to write a capture inside the repository: {p}")
    return p


def _find_pid():
    """Process id of the game window by title. Lazy imports: only the live path needs Windows APIs."""
    import ctypes

    from game_target import TITLE
    from winfocus import u

    hwnd = u.FindWindowW(None, TITLE)
    if not hwnd:
        raise SystemExit(f"no window titled {TITLE!r}; start the game or pass --pid")
    pid = ctypes.c_ulong()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def run(wr: WorldReader, args, out=sys.stdout, sleep=time.sleep) -> int:
    log = None
    if args.log:
        log = open(_check_log_path(args.log), "a", encoding="utf-8")  # noqa: SIM115 (closed in finally)
    n = 0
    try:
        while True:
            ws = wr.read()
            if args.actors:
                print("\n".join(census_lines(wr.report)) or "no actors read", file=out)
                return 0
            raw = None
            if args.raw and ws.enemies:
                nearest = next((e for e in ws.enemies if e.dist is not None), ws.enemies[0])
                b = wr.reader.read(nearest.id, min(args.raw, RAW_MAX))
                raw = None if b is None else b.hex()
            if args.json:
                print(json.dumps(_to_jsonable(ws, wr.report, raw)), file=out)
            else:
                print(format_line(ws, wr.report, args.max_guards), file=out)
            if log is not None:
                log.write(json.dumps(_to_jsonable(ws, wr.report, raw)) + "\n")
                log.flush()
            out.flush()
            n += 1
            if args.count and n >= args.count:
                return 0
            sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        if log is not None:
            log.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only world probe (never writes game memory, never sends input).")
    ap.add_argument("--pid", type=int, help="game process id (default: find the window by title)")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--count", type=int, default=0, help="stop after N lines (0 = until Ctrl+C)")
    ap.add_argument("--max-guards", type=int, default=6)
    ap.add_argument("--json", action="store_true", help="print JSON lines instead of text")
    ap.add_argument("--log", help="also append JSON lines here (must be outside the repository)")
    ap.add_argument("--raw", type=int, default=0, help="also log this many raw bytes of the nearest guard (max 4096)")
    ap.add_argument("--actors", action="store_true", help="print one census of actor source file names and exit")
    args = ap.parse_args(argv)
    if args.interval < 0.05:
        ap.error("--interval below 0.05 s is not useful")
    pid = args.pid or _find_pid()
    try:
        wr, close = open_for_pid(pid, args.profile)
    except (ValueError, OSError) as e:
        print(f"cannot open the game read-only: {e}", file=sys.stderr)
        return 2
    try:
        return run(wr, args)
    finally:
        close()


if __name__ == "__main__":
    raise SystemExit(main())
