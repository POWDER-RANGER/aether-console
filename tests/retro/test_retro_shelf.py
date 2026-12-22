"""The shelf: licences, pinned files, downloads only on request, and its cards in the Game Library."""

import hashlib
import io
import json
import re
from pathlib import Path

import game_catalog
import launch_plan
import pytest
import retro_machine as rm
import retro_shelf as rs

ROOT = Path(__file__).resolve().parents[2]
FREE = ("Zlib", "MIT", "GPL-3.0")


def fake_game(data=b"SYNTHETIC cartridge", url="https://example.invalid/walk.gb"):
    rom = {"file": "walk.gb", "url": url, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return {"id": "walk", "title": "Synthetic walk", "author": "nobody", "about": "Walk.", "license": "MIT", "rom": rom}


def test_every_shelf_game_names_its_author_licence_and_one_exact_file():
    for ident, game in rs.load().items():
        assert re.fullmatch(r"[a-z0-9-]+", ident)
        assert game["author"] and game["license"].startswith(FREE) and game["license_page"].startswith("https://")
        assert re.fullmatch(r"[0-9a-f]{64}", game["rom"]["sha256"]) and 0 < game["rom"]["size"] <= rs.MAX_ROM
        assert re.search(r"/[0-9a-f]{40}/", game["rom"]["url"]), "the source must be pinned to one commit"
        assert Path(game["rom"]["file"]).name == game["rom"]["file"]
        cheats = [rm.Cheat.from_dict(c) for c in game["cheats"]]
        assert len({c.id for c in cheats}) == len(cheats) >= 2


def test_no_cartridge_file_is_in_the_repository():
    folders = [ROOT / name for name in ("game-packs", "scripts", "tests", "docs", "src")]
    assert not [p for f in folders for p in f.rglob("*") if p.suffix.lower() in (".gb", ".gbc", ".nes", ".gba")]


def test_a_download_is_kept_only_when_it_is_the_tested_file(tmp_path):
    good = b"SYNTHETIC cartridge"
    game, asked = fake_game(good), []

    def opener(data):
        def open_(url, timeout):
            asked.append(url)
            return io.BytesIO(data)

        return open_

    assert not rs.installed(game, tmp_path)
    for wrong in (b"something else here", good + b"!", b""):
        with pytest.raises(ValueError, match="not the tested file"):
            rs.fetch(game, tmp_path, opener(wrong))
    assert not (tmp_path / "games").exists()
    path = rs.fetch(game, tmp_path, opener(good))
    assert path.read_bytes() == good and rs.installed(game, tmp_path)
    assert set(asked) == {game["rom"]["url"]}
    with pytest.raises(ValueError, match="https"):
        rs.fetch(fake_game(url="http://example.invalid/walk.gb"), tmp_path, opener(good))


def test_the_cards_offer_a_download_then_play_and_never_touch_the_network(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "load", lambda: {"walk": fake_game()})
    monkeypatch.setattr(rs, "emulator_ready", lambda: True)
    monkeypatch.setattr(rs.urllib.request, "urlopen", lambda *a, **k: pytest.fail("the shelf went online by itself"))
    (card,) = game_catalog.retro_cards(tmp_path)
    assert card.platform == "Retro arcade" and card.get == "Get it free (1 KB)" and not card.installed
    assert "nobody" in card.description and "MIT" in card.description
    path = rs.rom_path(fake_game(), tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"SYNTHETIC cartridge")
    (card,) = game_catalog.retro_cards(tmp_path)
    assert card.installed and card.get is None and card.window_title == "Æther Retro | Synthetic walk"
    assert card.arguments == (str(rs.PLAYER), "--game", "walk") and card.executable in card.also_runs_as


def test_without_the_emulator_the_cards_say_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "emulator_ready", lambda: False)
    for card in game_catalog.retro_cards(tmp_path):
        assert not card.installed and card.get is None and "PyBoy" in card.problem


def test_the_players_own_files_get_their_own_shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "emulator_ready", lambda: True)
    folder = tmp_path / "my cartridges"
    folder.mkdir()
    (folder / "Home Made!.gb").write_bytes(b"x")
    (folder / "notes.txt").write_text("not a game")
    (card,) = (c for c in game_catalog.retro_cards(tmp_path) if c.platform == "My own cartridges")
    assert card.title == "Home Made!" and card.id.startswith("own-home-made-") and card.installed
    assert card.arguments[-2:] == ("--own", card.id)


def test_a_running_python_does_not_block_a_retro_game_from_starting(tmp_path, monkeypatch):
    monkeypatch.setattr(rs, "load", lambda: {"walk": fake_game()})
    monkeypatch.setattr(rs, "emulator_ready", lambda: True)
    monkeypatch.setattr(rs, "installed", lambda *a: True)
    (card,) = game_catalog.retro_cards(tmp_path)
    plan = launch_plan.plan_launch(
        card,
        None,
        window_of=lambda c: 0,
        attached_hwnd=None,
        starting=lambda: False,
        executable_running=lambda name: True,
    )
    assert plan.action == launch_plan.START


def test_a_gesture_is_passed_on_once_and_an_old_one_is_thrown_away(tmp_path):
    assert rs.take_request(tmp_path) is None
    rs.ask("ai", tmp_path)
    assert rs.take_request(tmp_path) == "ai" and rs.take_request(tmp_path) is None
    (tmp_path / rs.REQUEST).write_text(json.dumps({"action": "ai", "at": 1}), encoding="utf-8")
    assert rs.take_request(tmp_path) is None and not (tmp_path / rs.REQUEST).exists()
