"""The block on Cradle's keyboard and mouse, without Cradle: each layer in a process of its own.

test_cradle_checkout.py runs the same block under a real Cradle checkout.
"""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def child(code):
    """The hook cannot be taken out again, so nothing here runs in the test process."""
    code = f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import cradle_guard\n{code}"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def refused(attempt, error="cradle_guard.OutputBlocked"):
    return child(
        f"cradle_guard.install()\ntry:\n    {attempt}\nexcept {error}:\n    print('refused')\nelse:\n    print('went out')"
    )


@pytest.mark.parametrize(
    "attempt",
    [
        "import pyautogui; pyautogui.keyDown('w')",
        "import pydirectinput; pydirectinput.press('w')",
        "from ahk import AHK; AHK()",
        "import win32api; win32api.keybd_event(65, 0, 0, 0)",
        "from pynput.keyboard import Controller; Controller()",
        "import vgamepad; vgamepad.VX360Gamepad()",
        "import ctypes; ctypes.CDLL('user32')",
        "import ctypes; ctypes.CDLL('C:/Windows/System32/USER32.dll')",
        "import ctypes; ctypes.pythonapi.SendInput",
    ],
)
def test_no_way_to_send_input(attempt):
    assert refused(attempt) == "refused"


def test_no_other_program_can_be_started():
    assert refused("import subprocess; subprocess.Popen([sys.executable, '-V'])", "PermissionError") == "refused"
    assert refused("import os; os.system('echo')", "PermissionError") == "refused"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_ways_to_start_a_program():
    spawn = "import os; os.spawnv(os.P_WAIT, sys.executable, [sys.executable, '-V'])"
    assert refused(spawn, "PermissionError") == "refused"
    helper = "import multiprocessing as m; m.get_context('spawn').Process(target=print).start()"
    assert refused(helper, "PermissionError") == "refused"


def test_the_host_starts_while_it_waits_for_the_next_command():
    """On Windows, numpy used to hang on a standard input that another thread was reading."""
    code = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import cradle_host, threading, time\n"
        "commands, answers = cradle_host.open_channel()\n"
        "threading.Thread(target=commands.readline, daemon=True).start()\n"
        "time.sleep(0.5)\nimport numpy\nprint('to the log')\n"
        "answers.write('started\\n'); answers.flush()\nimport os; os._exit(0)"
    )
    pipes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    with subprocess.Popen([sys.executable, "-c", code], **pipes) as host:
        try:
            host.wait(timeout=60)  # standard input stays open, as the console keeps it
        finally:
            host.kill()
        assert host.stdout.read() == "started\n", host.stderr.read()


def test_nothing_leaves_this_pc():
    assert refused("import socket; socket.create_connection(('203.0.113.1', 80), 1)", "ConnectionError") == "refused"
    udp = "import socket; socket.socket(type=socket.SOCK_DGRAM).sendto(b'x', ('192.0.2.1', 9))"
    assert refused(udp, "ConnectionError") == "refused"
    assert refused("import socket; socket.getaddrinfo('api.openai.com', 443)", "ConnectionError") == "refused"
    local = "import socket; s = socket.create_server(('127.0.0.1', 0)); socket.create_connection(s.getsockname(), 5)"
    assert refused(local) == "went out"


def test_a_block_that_comes_too_late_is_an_error():
    code = "from types import ModuleType\nsys.modules['pyautogui'] = ModuleType('pyautogui')\n"
    assert refused_late(code) == "too late"


def refused_late(code):
    return child(f"{code}try:\n    cradle_guard.install()\nexcept RuntimeError:\n    print('too late')")


CRADLE = """
from types import ModuleType
gui = cradle_guard.install()
for name in ("cradle", "cradle.gameio", "cradle.gameio.io_env"):
    sys.modules[name] = ModuleType(name)
    sys.modules[name].__path__ = []
io_env = sys.modules["cradle.gameio.io_env"]
sys.modules["cradle"].gameio = sys.modules["cradle.gameio"]
sys.modules["cradle.gameio"].io_env = io_env
for name in cradle_guard.SENDERS:
    setattr(io_env, name, getattr(gui, name))
class IOEnvironment:
    def key_press(self, key): io_env.key_down(key)
    def mouse_move(self, x, y, relative): io_env.mouse_move_to(x, y)
    def mouse_scroll(self, way, amount): io_env.mouse_wheel_scroll(amount)
io_env.IOEnvironment = IOEnvironment
"""


def test_the_proof_passes_only_when_every_way_out_is_shut():
    assert "mouse_click" in child(CRADLE + "print(cradle_guard.prove(gui))")
    ways = {
        "another sender": "io_env.mouse_click = lambda *_: None",
        "its own input module": "sys.modules['cradle.gameio.gui_utils'] = ModuleType('real')",
        "a skill that still types": "IOEnvironment.key_press = lambda self, key: None",
    }
    for hole in ways.values():
        prove = f"{hole}\ntry:\n    cradle_guard.prove(gui)\nexcept RuntimeError:\n    print('not proven')"
        assert child(CRADLE + prove) == "not proven"
