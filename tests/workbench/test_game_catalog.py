"""SYNTHETIC fixture profiles for the workbench game catalog. No real titles, storefront data or game files."""

import json
import ntpath
import posixpath
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from game_catalog import EPIC_LIBRARY, launcher_from_command, local_catalog, same_executable  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def write_profiles(folder, profiles):
    (folder / "installed-game-profiles.json").write_text(json.dumps(profiles), encoding="utf-8")


def local(ident, **extra):
    profile = {
        "id": ident,
        "title": f"Synthetic {ident}",
        "shelf": "Local",
        "launch": "local",
        "executable": f"games/{ident}/run.exe",
        "window_title": f"Synthetic {ident} window",
    }
    profile.update(extra)
    return profile


@pytest.fixture
def env(tmp_path):
    profiles, home, data = tmp_path / "profiles", tmp_path / "home", tmp_path / "programdata"
    for folder in (profiles, home, data):
        folder.mkdir()
    return profiles, home, data


def catalog(env):
    profiles, home, data = env
    return {card.id: card for card in local_catalog(profiles, home, data)}


def install(home, ident):
    exe = home / "games" / ident / "run.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"SYNTHETIC")
    return exe


def test_shipped_example_profiles_still_load_without_installs(tmp_path):
    cards = local_catalog(SCRIPTS, tmp_path, tmp_path)
    assert len(cards) == 4
    assert all(not card.installed and card.problem is None for card in cards)
    assert {card.platform for card in cards} == {"GOG", "Epic Games"}
    hinted = next(card for card in cards if card.executable)
    assert hinted.window_title and hinted.hint


def test_installed_and_missing_local_profiles(env):
    profiles, home, _ = env
    write_profiles(profiles, [local("alpha"), local("beta")])
    install(home, "alpha")
    cards = catalog(env)
    assert cards["alpha"].installed and cards["alpha"].problem is None
    assert not cards["beta"].installed and cards["beta"].problem is None


def test_one_malformed_profile_does_not_hide_the_others(env):
    profiles, home, _ = env
    write_profiles(
        profiles, [local("alpha"), {"id": "broken", "title": "Synthetic broken"}, "not an object", local("gamma")]
    )
    install(home, "alpha")
    install(home, "gamma")
    cards = local_catalog(*env)
    assert [c.id for c in cards] == ["alpha", "broken", "invalid-2", "gamma"]
    assert cards[0].installed and cards[3].installed
    assert not cards[1].installed and "shelf" in cards[1].problem
    assert not cards[2].installed and "object" in cards[2].problem
    assert cards[2].title == "Unnamed profile 3" and cards[2].platform == "Needs attention"


def test_duplicate_ids_keep_the_first_and_report_the_rest(env):
    profiles, home, _ = env
    write_profiles(profiles, [local("alpha"), local("alpha", executable="games/other/run.exe")])
    install(home, "alpha")
    cards = local_catalog(*env)
    assert [c.id for c in cards] == ["alpha", "invalid-1"]
    assert cards[0].installed
    assert not cards[1].installed and "duplicate" in cards[1].problem


def test_card_ids_are_unique_even_when_bad_profiles_reuse_them(env):
    profiles, _, _ = env
    write_profiles(profiles, [local("alpha", launch="teleport"), local("alpha"), local("alpha")])
    ids = [c.id for c in local_catalog(*env)]
    assert len(ids) == len(set(ids)) == 3


def test_unknown_launch_type_is_an_honest_unsupported_state(env):
    profiles, _, _ = env
    write_profiles(profiles, [local("alpha", launch="steam")])
    card = catalog(env)["alpha"]
    assert not card.installed and not card.launch_uri and "'steam' is not supported" in card.problem


@pytest.mark.parametrize(
    "path",
    ["../outside/run.exe", "games/../../run.exe", "/abs/run.exe", "C:\\Games\\run.exe", "\\\\host\\share\\run.exe"],
)
def test_executable_must_stay_inside_home(env, path):
    profiles, _, _ = env
    write_profiles(profiles, [local("alpha", executable=path)])
    card = catalog(env)["alpha"]
    assert not card.installed and card.executable is None and "relative path" in card.problem


def test_local_profile_needs_a_window_title_to_attach(env):
    profiles, home, _ = env
    profile = local("alpha")
    del profile["window_title"]
    write_profiles(profiles, [profile])
    install(home, "alpha")
    card = catalog(env)["alpha"]
    assert not card.installed and "window_title" in card.problem


def test_hint_is_confined_to_profile_folder_and_bounded(env, tmp_path):
    profiles, _, _ = env
    (tmp_path / "secret.json").write_text(json.dumps({"hint": "outside"}), encoding="utf-8")
    (profiles / "ok.json").write_text(json.dumps({"hint": "SYNTHETIC tip"}), encoding="utf-8")
    (profiles / "big.json").write_text(json.dumps({"hint": "x" * 70_000}), encoding="utf-8")
    (profiles / "list.json").write_text("[1, 2]", encoding="utf-8")
    write_profiles(
        profiles,
        [
            local("ok", hints="ok.json"),
            local("big", hints="big.json"),
            local("list", hints="list.json"),
            local("missing", hints="nope.json"),
            local("escape", hints="../secret.json"),
        ],
    )
    cards = catalog(env)
    assert cards["ok"].hint == "SYNTHETIC tip"
    assert cards["big"].hint is None and cards["list"].hint is None and cards["missing"].hint is None
    assert cards["escape"].hint is None and "relative path" in cards["escape"].problem


def epic_profile(ident="delta"):
    return {
        "id": ident,
        "title": "Synthetic launcher title",
        "shelf": "Launcher",
        "launch": "epic",
        "epic_app": "SyntheticApp",
        "install_check": "bin/run.exe",
    }


def write_manifest(data, entry):
    manifest = data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({"InstallationList": [entry]}), encoding="utf-8")


def test_launcher_profile_ready_only_with_install_and_ids(env, tmp_path):
    profiles, _, data = env
    folder = tmp_path / "installs" / "synthetic"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin/run.exe").write_bytes(b"SYNTHETIC")
    entry = {"AppName": "SyntheticApp", "InstallLocation": str(folder), "NamespaceId": "ns", "ItemId": "item"}
    write_manifest(data, entry)
    write_profiles(profiles, [epic_profile()])
    card = catalog(env)["delta"]
    assert not card.installed and "launch ids" in card.problem

    (data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat").write_text(
        json.dumps({"InstallationList": [{**entry, "ArtifactId": "art"}]}), encoding="utf-8"
    )
    card = catalog(env)["delta"]
    assert card.installed and card.problem is None
    assert card.launch_uri == "com.epicgames.launcher://apps/ns%3Aitem%3Aart?action=launch&silent=true"
    assert card.window_exe == folder / "bin/run.exe" and card.anti_cheat and not card.launcher


@pytest.fixture
def new_launcher(env, tmp_path):
    """SYNTHETIC records in the format of the launcher previewed in October 2026."""
    folder = tmp_path / "installs" / "synthetic"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin/run.exe").write_bytes(b"SYNTHETIC")
    local_data = tmp_path / "local"
    records = local_data / "com.epicgames.eglv2" / "installations.jsonl"
    records.parent.mkdir(parents=True)
    row = {"installationId": "A1", "complete": True, "dir": str(folder), "namespace": "ns", "itemId": "item"}
    row["artifactId"] = "SyntheticApp"
    profiles, home, data = env

    def write(*rows, **profile):
        header = {"version": 1, "entries": 1}
        lines = [json.dumps(r) if isinstance(r, dict) else r for r in (header, *rows)]
        records.write_text("\n".join(lines), encoding="utf-8")
        write_profiles(profiles, [{**epic_profile(), **profile}])
        return local_catalog(profiles, home, data, local_data=local_data)[0]

    return row, write


def test_an_install_recorded_by_the_new_launcher_is_found(new_launcher):
    row, write = new_launcher
    card = write(row)
    assert card.installed
    assert card.launch_uri == "com.epicgames.launcher://apps/ns%3Aitem%3ASyntheticApp?action=launch&silent=true"
    assert write(row, {**row, "complete": False}, '{"installationId": "A1", "del').installed  # updating, half a line


def test_the_new_launchers_last_record_wins(new_launcher):
    row, write = new_launcher
    assert not write(row, {"installationId": "A1", "deleted": True}).installed
    assert not write({**row, "dir": "/nowhere"}).installed
    assert not write({**row, "parentInstallationId": "B2"}).installed  # an add-on, not the game
    assert not write({**row, "itemId": 7}).installed


def test_the_anti_cheat_guard_is_on_unless_the_profile_turns_it_off(new_launcher):
    row, write = new_launcher
    assert write(row).anti_cheat
    assert not write(row, anti_cheat=False).anti_cheat
    assert "anti_cheat" in write(row, anti_cheat="no").problem


def test_an_offline_card_asks_epic_for_the_offline_switches(new_launcher):
    row, write = new_launcher
    online = write(row, offline_switches=["-off", "-bot"], window_also=["bin/run_ac.exe"])
    offline = write(row, offline_switches=["-off", "-bot"], starts_offline=True)
    assert "arg=" not in online.launch_uri and online.offline_switches == ("-off", "-bot")
    assert online.window_also == (online.window_exe.with_name("run_ac.exe"),)
    assert offline.launch_uri == online.launch_uri + "&arg=-off&arg=-bot" and offline.starts_offline
    for bad in (["-a&action=uninstall"], ["-a b"], ["off"], "-off", [7]):
        assert "offline_switches" in write(row, offline_switches=bad).problem
    assert "starts_offline" in write(row, starts_offline=True).problem
    assert "relative path" in write(row, window_also=["../other.exe"]).problem


def test_plain_arguments_and_a_live_source_belong_to_the_offline_start(new_launcher):
    row, write = new_launcher
    extra = {"offline_switches": ["-off"], "offline_args": ["Url=127.0.0.1:23233"], "live_state": "rlbot"}
    offline = write(row, starts_offline=True, **extra)
    assert offline.launch_uri.endswith("&arg=-off&arg=Url%3D127.0.0.1%3A23233") and offline.live_state == "rlbot"
    assert offline.offline_switches == ("-off",)  # an argument is never proof of an offline start
    assert "arg=" not in write(row, **extra).launch_uri
    for bad in (["Url=a b"], ["Url=x&action=uninstall"], ["Url=http://x/y"], "Url=1"):
        assert "offline_args" in write(row, offline_args=bad).problem
    assert "live_state" in write(row, live_state="other").problem


def test_launcher_card_needs_the_registered_launcher(env, tmp_path):
    profiles, home, data = env
    write_profiles(profiles, [{"id": "shop", "title": "Synthetic shop", "shelf": "Shop", "launch": "epic_launcher"}])
    card = catalog(env)["shop"]
    assert card.launcher and not card.installed and card.launch_uri is None and card.problem is None
    exe = tmp_path / "EpicGamesLauncher.exe"
    card = local_catalog(profiles, home, data, epic_exe=exe)[0]
    assert card.installed and card.window_exe == exe and card.launch_uri == EPIC_LIBRARY


def test_the_registered_launcher_must_be_epics_own_file(tmp_path):
    exe = tmp_path / "A folder" / "EpicGamesLauncher.exe"
    exe.parent.mkdir()
    assert launcher_from_command(f'"{exe}" "%1"') is None  # registered, but the file is gone
    exe.write_bytes(b"SYNTHETIC")
    (tmp_path / "other.exe").write_bytes(b"SYNTHETIC")
    assert launcher_from_command(f'"{exe}" "%1"') == launcher_from_command(f"{exe} %1") == exe
    for command in (f'"{tmp_path / "other.exe"}" "%1"', "EpicGamesLauncher.exe %1", "", None):
        assert launcher_from_command(command) is None


def test_malformed_launcher_manifest_is_not_installed(env):
    profiles, _, data = env
    manifest = data / "Epic/UnrealEngineLauncher/LauncherInstalled.dat"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{"InstallationList": ["x", 3, null]}', encoding="utf-8")
    write_profiles(profiles, [epic_profile()])
    card = catalog(env)["delta"]
    assert not card.installed and card.problem is None


def test_profile_file_must_hold_a_list(env):
    profiles, _, _ = env
    (profiles / "installed-game-profiles.json").write_text('{"id": "alpha"}', encoding="utf-8")
    with pytest.raises(ValueError, match="list"):
        local_catalog(*env)


def test_windows_executable_identity_ignores_case_and_slashes():
    assert same_executable("C:\\Games\\Synthetic\\Run.EXE", "c:/games/synthetic/run.exe", flavor=ntpath)
    assert same_executable("C:\\Games\\.\\Synthetic\\run.exe", "C:\\Games\\Synthetic\\run.exe", flavor=ntpath)
    assert not same_executable("C:\\Games\\Synthetic\\run.exe", "C:\\Games\\Other\\run.exe", flavor=ntpath)
    assert not same_executable("/games/Run.exe", "/games/run.exe", flavor=posixpath)
    assert not same_executable(None, "/games/run.exe")


# ---- hash-pinned absolute executable (an install outside the home folder)


def pinned(ident, exe, sha, **extra):
    profile = local(ident, executable_absolute=str(exe), sha256=sha, **extra)
    del profile["executable"]
    return profile


def test_pinned_absolute_executable_launches_only_when_the_hash_matches(env, tmp_path):
    import hashlib

    profiles, home, data = env
    exe = tmp_path / "outside" / "game.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"tested build")
    good = hashlib.sha256(b"tested build").hexdigest()
    write_profiles(profiles, [pinned("ok", exe, good), pinned("bad", exe, "0" * 64)])
    ok, bad = local_catalog(profiles, home, data)
    assert ok.installed and ok.executable == exe
    assert not bad.installed and "tested build" in bad.description
    exe.write_bytes(b"replaced")  # a changed file no longer launches
    assert not local_catalog(profiles, home, data)[0].installed


def test_pinned_profile_rejects_relative_paths_and_bad_hashes(env):
    profiles, home, data = env
    write_profiles(
        profiles,
        [
            pinned("rel", "games/x.exe", "a" * 64),
            pinned("short", Path("C:/x.exe") if sys.platform == "win32" else "/x", "abc"),
        ],
    )
    for card in local_catalog(profiles, home, data):
        assert not card.installed and card.problem


def test_epic_manifests_add_new_games_and_leave_hand_made_profiles_alone(env, tmp_path):
    profiles, home, data = env
    write_profiles(profiles, [epic_profile()])
    kept = (profiles / "installed-game-profiles.json").read_text(encoding="utf-8")
    folder = tmp_path / "installs" / "synthetic"
    (folder / "bin").mkdir(parents=True)
    (folder / "bin/run.exe").write_bytes(b"SYNTHETIC")
    other = tmp_path / "installs" / "second"
    other.mkdir(parents=True)
    (other / "Play.exe").write_bytes(b"SYNTHETIC")
    manifests = data / "Epic/EpicGamesLauncher/Data/Manifests"
    manifests.mkdir(parents=True)
    (manifests / "kept.item").write_text(
        json.dumps(
            {
                "AppName": "SyntheticApp",
                "DisplayName": "Should not replace the profile",
                "InstallLocation": str(folder),
                "LaunchExecutable": "bin/run.exe",
                "CatalogNamespace": "ns",
                "CatalogItemId": "item",
                "ArtifactId": "art",
            }
        ),
        encoding="utf-8",
    )
    (manifests / "fresh.item").write_text(
        json.dumps(
            {
                "AppName": "SecondApp",
                "DisplayName": "Synthetic second title",
                "InstallLocation": str(other),
                "LaunchExecutable": "Play.exe",
                "CatalogNamespace": "ns2",
                "CatalogItemId": "item2",
                "ArtifactId": "art2",
            }
        ),
        encoding="utf-8",
    )
    (data / "Epic/EpicGamesLauncher/Data/LauncherInstalled.dat").write_text(
        json.dumps(
            {
                "InstallationList": [
                    {
                        "AppName": "SecondApp",
                        "InstallLocation": str(other),
                        "NamespaceId": "ns2",
                        "ItemId": "item2",
                        "ArtifactId": "art2",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    cards = {card.id: card for card in local_catalog(profiles, home, data)}
    assert cards["delta"].title == "Synthetic launcher title"
    assert cards["delta"].installed
    assert "epic_secondapp" in cards
    assert cards["epic_secondapp"].title == "Synthetic second title"
    assert cards["epic_secondapp"].installed
    assert cards["epic_secondapp"].window_exe == other / "Play.exe"
    assert list(cards).count("delta") == 1
    assert (profiles / "installed-game-profiles.json").read_text(encoding="utf-8") == kept
    again = [card.id for card in local_catalog(profiles, home, data)]
    assert again.count("epic_secondapp") == 1
