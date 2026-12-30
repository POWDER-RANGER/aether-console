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


def test_a_retro_game_is_asked_to_use_its_own_ai_and_no_virtual_pad_is_made(monkeypatch, tmp_path):
    monkeypatch.setenv("AETHER_RETRO_HOME", str(tmp_path))
    game = SimpleNamespace(id="retro-libbet", arguments=("retro_play.py", "--game", "libbet"))
    fake = SimpleNamespace(
        game_up=lambda: True, game_focused=lambda: True, game=game, line=MagicMock(), log=MagicMock()
    )
    fake.store = SimpleNamespace(ai_block=lambda: "")
    monkeypatch.setattr(ranger_console, "VGamepadAdapter", lambda **_: pytest.fail("a virtual pad was made"))
    ranger_console.Console.start_ai(fake)
    assert ranger_console.retro_shelf.take_request() == "ai"
    fake.log.append.assert_called_once_with("retro_ai_asked", game="retro-libbet")
