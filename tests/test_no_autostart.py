"""Opening the console must not start a game."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402


def test_a_game_starts_only_when_named():
    assert ranger_console.requested_game(["ranger_console.py"]) is None
    assert ranger_console.requested_game(["ranger_console.py", "--game="]) is None
    assert ranger_console.requested_game(["ranger_console.py", "--game=mgs1"]) == "mgs1"
