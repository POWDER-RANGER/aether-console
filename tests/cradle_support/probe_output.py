"""Run by test_cradle_checkout.py: calls every input function in a real Cradle checkout, with and without the block.

PyAutoGUI, PyDirectInput, AutoHotkey and SendInput are spies that write to a file, so nothing real can be sent in
either mode. "open" shows that the spies see what Cradle sends; "blocked" is the console's setup.

  probe_output.py open|blocked <checkout> <spy file> <run folder>
"""

import ctypes
import importlib
import json
import platform
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import cradle_guard  # noqa: E402
import cradle_host  # noqa: E402

mode, root, spy, run = sys.argv[1], *map(Path, sys.argv[2:5])


def seen(name):
    def record(*args, **kwargs):
        with spy.open("a") as out:
            out.write(name + "\n")

    return record


def spies():
    gui, direct, ahk = ModuleType("pyautogui"), ModuleType("pydirectinput"), ModuleType("ahk")
    for name in ("mouseDown", "mouseUp", "move", "moveTo", "scroll", "keyDown", "keyUp", "typewrite"):
        setattr(gui, name, seen(f"pyautogui.{name}"))
        setattr(direct, name, seen(f"pydirectinput.{name}"))
    ahk.AHK = lambda: SimpleNamespace(click=seen("ahk.click"), get_mouse_position=lambda: (0, 0))
    gui.size = lambda: (1920, 1080)
    gui.getActiveWindow = lambda: SimpleNamespace(left=0, top=0, width=1920, height=1080, title="x")
    gui.getWindowsWithTitle = lambda title: [gui.getActiveWindow()]
    platform.system = lambda: "Windows"
    ctypes.windll = SimpleNamespace(user32=SimpleNamespace(SendInput=seen("SendInput")))
    return {"pyautogui": gui, "pydirectinput": direct, "ahk": ahk}


found = spies()
time.sleep = lambda seconds: None
if mode == "blocked":
    cradle_host.load_cradle(root, run)
else:
    sys.modules.update(found)
    for name in ("win32gui", "win32process", "cradle.utils.image_utils", *cradle_guard.UNUSED_LIBRARIES):
        sys.modules[name] = cradle_guard._StandIn(name)
    sys.path.insert(0, str(root))
    for name in ("provider", "environment"):
        cradle_host._package(f"cradle.{name}", root / "cradle" / name)
    from cradle.config.config import Config

    Config.work_dir = str(run)
    importlib.import_module("cradle.gameio")

    Config().load_env_config(str(cradle_host.ENV / "env_config.json"))

import cradle.gameio.gui_utils as gui_utils  # noqa: E402
import cradle.gameio.io_env as io_env  # noqa: E402

env = io_env.IOEnvironment()
CALLS = {
    "key_press": lambda: env.key_press("w"),
    "key_press timed": lambda: env.key_press("w", 1),
    "key_press combination": lambda: env.key_press("w,space"),
    "key_hold": lambda: env.key_hold("w"),
    "key_release": lambda: env.key_release("w"),
    "keys_type": lambda: env.keys_type("hello"),
    "mouse_click_button": lambda: env.mouse_click_button("left"),
    "mouse_click_button timed": lambda: env.mouse_click_button("left", 1),
    "mouse_hold": lambda: env.mouse_hold("right"),
    "mouse_release": lambda: env.mouse_release("right"),
    "mouse_move": lambda: env.mouse_move(5, 5),
    "mouse_move relative": lambda: env.mouse_move(5, 5, relative=True),
    "mouse_move_normalized": lambda: env.mouse_move_normalized(0.5, 0.5),
    "mouse_drag": lambda: env.mouse_drag(1, 1, 2, 2),
    "mouse_scroll": lambda: env.mouse_scroll("WU", 3),
    "gui key_down": lambda: gui_utils.key_down("w"),
    "gui key_up": lambda: gui_utils.key_up("w"),
    "gui type_keys": lambda: gui_utils.type_keys("w"),
    "gui mouse_click": lambda: gui_utils.mouse_click(1, "left"),
    "gui mouse_button_down": lambda: gui_utils.mouse_button_down("left"),
    "gui mouse_button_up": lambda: gui_utils.mouse_button_up("left"),
    "gui mouse_move_to": lambda: gui_utils.mouse_move_to(1, 1, relative=True),
    "gui mouse_wheel_scroll": lambda: gui_utils.mouse_wheel_scroll(1),
}
outcome = {}
for name, call in CALLS.items():
    env.held_keys, env.held_buttons = [], []
    before = spy.read_text().count("\n") if spy.exists() else 0
    try:
        call()
        outcome[name] = "returned"
    except cradle_guard.OutputBlocked:
        outcome[name] = "refused"
    outcome[name] += f" {(spy.read_text().count(chr(10)) if spy.exists() else 0) - before}"
Path(run / "outcome.json").write_text(json.dumps(outcome))
