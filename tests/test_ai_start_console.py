"""A grant that found no game window logged nothing (live 2026-12-21), so a refused start is logged."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

if sys.platform != "win32":
    pytest.skip("ranger_console loads Win32 at import", allow_module_level=True)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402


def test_a_refused_start_is_logged_with_its_reason():
    fake = SimpleNamespace(game_up=lambda: False, game_focused=None, line=MagicMock(), log=MagicMock())
    fake.store = SimpleNamespace(ai_block=lambda: "")
    ranger_console.Console.start_ai(fake)
    fake.log.append.assert_called_once_with("ai_refused", reason="no game window", game_up=False, focus_check=False)
