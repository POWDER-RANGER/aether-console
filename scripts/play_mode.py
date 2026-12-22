"""Was this game started offline? The one place that decides whether the AI player may touch a guarded game.

The mode is not guessed from the picture. A game that is guarded by an anti-cheat can be started with its publisher's
own offline switch, and that switch stays in the process's command line for as long as it runs. The AI may play only
when the switch is there and no anti-cheat is running. Anything unknown counts as online.

To use a better source later, replace read_start() or online_reason(); nothing else looks at the mode.
"""

import ctypes as ct
import re
from dataclasses import dataclass

SERVICES = ("EasyAntiCheat_EOS", "EasyAntiCheat")
QUERY_LIMITED = 0x1000  # what Task Manager asks for; it cannot read the process's memory
COMMAND_LINE = 60  # ProcessCommandLineInformation


@dataclass(frozen=True)
class Start:
    anti_cheat: bool | None  # None: could not be determined
    switches: frozenset | None  # which of the offline switches it was started with; None: could not be read


def online_reason(start, title, playlist=None):
    """Why the AI must stay off, in words for the player, or "" when the offline start is proven.

    playlist: what the running game itself reports, when it reports a match that is not known to be offline. It can
    only take permission away: a game that reports nothing is judged by its start alone.
    """
    if start.anti_cheat is None or (not start.anti_cheat and start.switches is None):
        return f"Windows would not say how {title} was started, so the AI player stays off."
    if start.anti_cheat:
        return f"{title} is running with its anti-cheat, so you play and the AI player stays off."
    if not start.switches:
        return f"{title} was not started offline, so the AI player stays off."
    if playlist is not None:
        return f"{title} reports a match that is not offline (playlist {playlist}), so the AI player stays off."
    return ""


def switches_in(command, wanted):
    """Which switches stand in a command line as words of their own. Epic puts a sign-in code in the same line, so the
    line itself is never returned, logged or kept."""
    words = {word.replace('"', "").casefold() for word in re.findall(r'(?:"[^"]*"|\S)+', command)}
    return frozenset(switch for switch in wanted if switch.casefold() in words)


def is_anti_cheat(name):
    name = name.casefold()
    return name.startswith("easyanticheat") or name.endswith("_eac.exe") or name == "start_protected_game.exe"


def anti_cheat_running():
    import psutil

    try:
        for name in SERVICES:
            try:
                if psutil.win_service_get(name).status() != "stopped":
                    return True
            except psutil.NoSuchProcess:
                continue  # not installed
        return any(is_anti_cheat(p.info["name"] or "") for p in psutil.process_iter(["name"]))
    except (psutil.Error, OSError):
        return None


def command_line(pid):
    """The command line Windows keeps for a process, or None. Windows hands it over; the process is not read."""
    kernel, nt = ct.WinDLL("kernel32", use_last_error=True), ct.WinDLL("ntdll")
    kernel.OpenProcess.argtypes, kernel.OpenProcess.restype = (ct.c_ulong, ct.c_int, ct.c_ulong), ct.c_void_p
    kernel.CloseHandle.argtypes = (ct.c_void_p,)
    nt.NtQueryInformationProcess.argtypes = (ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_ulong, ct.c_void_p)
    handle = kernel.OpenProcess(QUERY_LIMITED, False, pid)
    if not handle:
        return None
    try:
        buffer = ct.create_string_buffer(80_000)  # a header, then at most 32,767 characters
        if nt.NtQueryInformationProcess(handle, COMMAND_LINE, buffer, len(buffer), None):
            return None
        size = ct.c_ushort.from_buffer(buffer).value
        start = ct.c_void_p.from_buffer(buffer, ct.sizeof(ct.c_void_p)).value - ct.addressof(buffer)
        return buffer.raw[start : start + size].decode("utf-16-le", "replace")
    finally:
        kernel.CloseHandle(handle)


def read_start(pid, wanted):
    """The anti-cheat is looked for first: a guarded process is never opened, not even to ask for its command line."""
    guarded = anti_cheat_running()
    if guarded is not False:
        return Start(guarded, None)
    command = command_line(pid)
    return Start(False, None if command is None else switches_in(command, wanted))
