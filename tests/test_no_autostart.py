"""Opening the console must not start a game."""

import ast
import sys
from pathlib import Path

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402


def test_a_game_starts_only_when_named():
    assert ranger_console.requested_game(["ranger_console.py"]) is None
    assert ranger_console.requested_game(["ranger_console.py", "--game="]) is None
    assert ranger_console.requested_game(["ranger_console.py", "--game=mgs1"]) == "mgs1"
    assert ranger_console.requested_game(["ranger_console.py", "--game=__aether_library_only__"]) is None


def test_a_game_is_launched_only_from_the_library_or_a_named_game():
    """Every caller of launch_game is a library card's button or the explicit --game handler."""
    tree = ast.parse(Path(ranger_console.__file__).read_text(encoding="utf-8"))
    callers = {
        function.name
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Attribute) and node.attr in ("launch_game", "autolaunch")
    }
    assert callers == set(["__init__", "autolaunch", "open_library"])
