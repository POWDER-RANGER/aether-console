"""Look at the VR program's file without running it: is it the right one, and what does it use to keep time?

    python -m training.mgs_vr.probe "<game folder>/mgsvr.exe"

Reads the file only. Prints its hash (for the read-only profile and the speed tool's check), whether it is 32-bit, and
which clock, screen, sound and controller functions it asks Windows for. A function it looks up while running does not
show here.
"""

import hashlib
import struct
import sys
from pathlib import Path

HOOKED = {  # what OpenSpeedy scales, from its README and source
    "sleep", "sleepex", "settimer", "timegettime", "gettickcount", "gettickcount64", "queryperformancecounter",
    "getsystemtimeasfiletime", "getsystemtimepreciseasfiletime", "setwaitabletimer", "setwaitabletimerex",
    "waitforsingleobject", "waitforsingleobjectex", "waitformultipleobjects", "waitformultipleobjectsex",
}  # fmt: skip
TIMERS = HOOKED | {"timesetevent", "getsystemtime", "getlocaltime", "msgwaitformultipleobjects", "timebeginperiod"}
SINGLE = {"createmutexa", "createmutexw", "findwindowa", "findwindoww"}  # ways a game refuses a second copy
SCREEN, SOUND, PAD = ("ddraw", "d3d"), ("dsound",), ("dinput", "xinput")


def imports(data):
    """{dll: [function, ...]} and the bit width, from a Windows program's bytes."""
    if data[:2] != b"MZ":
        raise ValueError("not a Windows program")
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe : pe + 4] != b"PE\0\0":
        raise ValueError("not a Windows program")
    sections, opt_size = struct.unpack_from("<H", data, pe + 6)[0], struct.unpack_from("<H", data, pe + 20)[0]
    opt = pe + 24
    wide = struct.unpack_from("<H", data, opt)[0] == 0x20B
    table = struct.unpack_from("<I", data, opt + (112 if wide else 96) + 8)[0]
    spans = []
    for i in range(sections):
        size, at, raw_size, raw = struct.unpack_from("<IIII", data, opt + opt_size + 40 * i + 8)
        spans.append((at, max(size, raw_size), raw))

    def offset(rva):
        for at, size, raw in spans:
            if at <= rva < at + size:
                return rva - at + raw
        raise ValueError("the program's import list is damaged or packed")

    def text(rva):
        at = offset(rva)
        return data[at : data.index(b"\0", at)].decode("ascii", "replace")

    found, at = {}, offset(table) if table else None
    while at is not None:
        names, _, _, dll, thunks = struct.unpack_from("<IIIII", data, at)
        if not dll:
            break
        entry, funcs, width = offset(names or thunks), [], 8 if wide else 4
        while value := struct.unpack_from("<Q" if wide else "<I", data, entry)[0]:
            by_number = value >> (8 * width - 1)
            funcs.append(f"#{value & 0xFFFF}" if by_number else text((value & 0x7FFFFFFF) + 2))
            entry += width
        found[text(dll).lower()] = funcs
        at += 20
    return found, 64 if wide else 32


def report(path):
    data = Path(path).read_bytes()
    found, bits = imports(data)
    used = {f.lower(): f for funcs in found.values() for f in funcs}
    dlls = sorted(found)
    pick = lambda starts: [d for d in dlls if d.startswith(starts)]
    timers = sorted(used[f] for f in used if f in TIMERS)
    return {
        "file": Path(path).name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "bits": bits,
        "timers": timers,
        "timers_the_speed_tool_misses": [t for t in timers if t.lower() not in HOOKED],
        "screen": pick(SCREEN),
        "sound": pick(SOUND),
        "controller": pick(PAD) + sorted(used[f] for f in used if f.startswith("joyget")),
        "may_refuse_a_second_copy": sorted(used[f] for f in used if f in SINGLE),
    }


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        raise SystemExit(__doc__)
    for key, value in report(args[0]).items():
        print(f"{key:30} {', '.join(map(str, value)) or 'none seen' if isinstance(value, list) else value}")


if __name__ == "__main__":
    main()
