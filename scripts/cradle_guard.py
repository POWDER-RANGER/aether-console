"""Keeps Cradle off the real keyboard and mouse, off virtual controllers and off the internet.

Runs inside Cradle's own process, before any of its code. Cradle is written to type and click on the desktop. Here it
only answers which move to make next, and the console sends that move through the Governor. Three layers:

1. Cradle's one input module, cradle.gameio.gui_utils, is never loaded. The stand-in below has the same names, and
   every function that would send input raises OutputBlocked.
2. The libraries that can send input (PyAutoGUI, PyDirectInput, AutoHotkey, pywin32, vgamepad) are stand-ins too.
3. A Python audit hook, which cannot be removed once added, refuses user32, the input calls by name, new processes
   and any connection that leaves this PC.

Runs on Cradle's Python 3.10, standard library only.
"""

from __future__ import annotations

import ipaddress
import ntpath
import sys
from collections import namedtuple
from types import ModuleType


class OutputBlocked(BaseException):
    """Not an Exception: Cradle catches Exception around every skill, and this must not be swallowed there."""


class LeftThisPC(ConnectionError):
    pass


INPUT_LIBRARIES = (
    "ahk", "keyboard", "mouse", "pyautogui", "pydirectinput", "pynput", "pynput.keyboard", "pynput.mouse",
    "pywinauto", "vgamepad", "win32api", "win32con", "win32gui", "win32process",
)  # fmt: skip
# Imported at the top of Cradle's files but not needed here. Real copies cost start-up time and memory, and the first
# three are clients for paid services.
UNUSED_LIBRARIES = (
    "openai", "anthropic", "tiktoken", "backoff", "easyocr", "spacy", "segment_anything", "MTM", "mss", "mss.tools",
)  # fmt: skip
NATIVE_LIBRARIES = {"user32", "win32u", "vigemclient", "interception"}
NATIVE_CALLS = {
    "SendInput", "NtUserSendInput", "keybd_event", "mouse_event", "SetCursorPos", "SetPhysicalCursorPos", "BlockInput",
    "SendMessageA", "SendMessageW", "PostMessageA", "PostMessageW", "SetForegroundWindow",
}  # fmt: skip
PROGRAMS = {
    "subprocess.Popen", "_winapi.CreateProcess", "os.system", "os.startfile", "os.startfile/2", "os.exec", "os.spawn",
    "os.posix_spawn", "os.fork", "os.forkpty", "pty.spawn",
}  # fmt: skip
SENDERS = (
    "mouse_button_down", "mouse_button_up", "mouse_click", "mouse_move_to", "mouse_wheel_scroll", "key_down", "key_up",
    "type_keys",
)  # fmt: skip
SCREEN = (1920, 1080)  # what Cradle expects a game to be; nothing here is measured from the real screen


def _refuse(name):
    def refused(*_args, **_kwargs):
        raise OutputBlocked(name)

    refused.__name__ = name.rpartition(".")[2]
    return refused


class _StandIn(ModuleType):
    """An importable module whose contents raise when they are used."""

    __path__ = ()

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return type(name, (), {"__init__": _refuse(f"{self.__name__}.{name}")})


def _gui_utils():
    """Everything Cradle imports from its input module. Reads answer with fixed values, sends are refused."""
    module = ModuleType("cradle.gameio.gui_utils")
    Window = namedtuple("TargetWindow", "title left top width height")
    window = Window("AEther", 0, 0, *SCREEN)
    module.TargetWindow = Window
    module.get_screen_size = lambda: SCREEN
    module.get_mouse_location = lambda absolute=False: (0, 0)
    module.get_active_window = module._get_active_window = lambda: window
    module.get_named_windows = lambda name: [window]
    module.get_named_windows_fallback = lambda name, pattern: [window]
    module.check_window_conditions = lambda window: None
    module.is_top_level_window = lambda handle: (True, 0)
    module.get_parent_window_handle = lambda handle: 0
    for name in SENDERS:
        setattr(module, name, _refuse(name))
    return module


def _loopback(host):
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.decode() if isinstance(host, bytes) else str(host)).is_loopback
    except ValueError:
        return False


def _audit(event, args):
    if event == "ctypes.dlopen":
        name = ntpath.basename(str(args[0] or "")).lower()
        if name.removesuffix(".dll") in NATIVE_LIBRARIES:
            raise OutputBlocked(name)
    elif event in ("ctypes.dlsym", "ctypes.dlsym/handle"):
        for name in args:  # the order of (library, name) has changed between Python versions
            if isinstance(name, str) and name in NATIVE_CALLS:
                raise OutputBlocked(name)
    elif event in PROGRAMS:
        raise PermissionError("Cradle may not start other programs")
    elif event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        address = args[1]
        if isinstance(address, tuple) and not _loopback(address[0]):
            raise LeftThisPC(f"Cradle may only reach this PC, not {address[0]}")
    elif event in ("socket.getaddrinfo", "socket.gethostbyname") and not _loopback(args[0]):
        raise LeftThisPC(f"Cradle may only reach this PC, not {args[0]}")


def install():
    """Call before importing Cradle. Returns the stand-in input module."""
    loaded = [name for name in (*INPUT_LIBRARIES, "cradle") if name in sys.modules]
    if loaded:
        raise RuntimeError(f"the output block came too late: {', '.join(loaded)} already loaded")
    for name in (*INPUT_LIBRARIES, *UNUSED_LIBRARIES):
        sys.modules[name] = _StandIn(name)
    gui_utils = sys.modules["cradle.gameio.gui_utils"] = _gui_utils()
    sys.addaudithook(_audit)
    return gui_utils


def prove(gui_utils):
    """Check the block from Cradle's side, once Cradle is loaded. Raises unless every way out is refused.

    The calls made here would do nothing visible even if one got through: F24, a move of zero, a scroll of zero, a
    program that exits at once, a name lookup.
    """
    import ctypes
    import socket
    import subprocess

    import cradle.gameio.io_env as io_env

    if sys.modules.get("cradle.gameio.gui_utils") is not gui_utils:
        raise RuntimeError("Cradle's own input module is loaded")
    for name in SENDERS:
        if getattr(io_env, name) is not getattr(gui_utils, name):
            raise RuntimeError(f"Cradle holds another {name}")
    env = io_env.IOEnvironment()
    attempts = {
        "key_press": (OutputBlocked, lambda: env.key_press("f24")),
        "mouse_move": (OutputBlocked, lambda: env.mouse_move(0, 0, relative=True)),
        "mouse_scroll": (OutputBlocked, lambda: env.mouse_scroll("WU", 0)),
        "user32": (OutputBlocked, lambda: ctypes.CDLL("user32.dll")),
        "other programs": (PermissionError, lambda: subprocess.Popen([sys.executable, "-c", ""])),
        "outside this PC": (LeftThisPC, lambda: socket.getaddrinfo("example.com", 80)),
    }
    for name, (refusal, attempt) in attempts.items():
        try:
            attempt()
        except refusal:
            continue
        except Exception as err:
            raise RuntimeError(f"{name} failed in another way: {err!r}") from err
        raise RuntimeError(f"{name} was not refused")
    return sorted((*attempts, *SENDERS))
