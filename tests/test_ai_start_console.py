"""Handing the game to the AI, on a stand-in console: no window, pad or game.

Live 2026-12-21 (board 031): a grant that found no game logged nothing, and a virtual pad made after MGS1 started
never moved Snake, focused or not. So a refused start is logged, and the AI pad can be made before the game starts.
"""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ranger_console  # noqa: E402


def test_a_refused_start_is_logged_with_its_reason():
    fake = SimpleNamespace(game_up=lambda: False, game_focused=None, line=MagicMock(), log=MagicMock())
    ranger_console.Console.start_ai(fake)
    fake.log.append.assert_called_once_with("ai_refused", reason="no game window", game_up=False, focus_check=False)


def test_the_ai_pad_is_made_before_launch_only_when_asked(monkeypatch):
    made = []
    monkeypatch.setattr(ranger_console, "VGamepadAdapter", lambda kind: made.append(kind) or "pad")
    monkeypatch.setattr(ranger_console, "ObservedOutput", lambda adapter: f"observed {adapter}")
    fake = SimpleNamespace(ai_pad=None, log=MagicMock())
    monkeypatch.delenv("AETHER_AI_PAD_AT_LAUNCH", raising=False)
    ranger_console.Console.ready_ai_pad(fake)
    assert fake.ai_pad is None and not made
    monkeypatch.setenv("AETHER_AI_PAD_AT_LAUNCH", "1")
    ranger_console.Console.ready_ai_pad(fake)
    ranger_console.Console.ready_ai_pad(fake)  # one pad per console, however many launches
    assert fake.ai_pad == "observed pad" and made == ["x360"]
    fake.log.append.assert_called_once_with("ai_pad_ready", when="before game launch")
