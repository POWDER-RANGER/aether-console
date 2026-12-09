"""SYNTHETIC Game Library launch decisions. Fake cards, windows and processes; no Win32 or launching."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import launch_plan as lp  # noqa: E402
from game_catalog import GameCard  # noqa: E402


def local(ident, installed=True):
    return GameCard(
        ident,
        f"Synthetic {ident}",
        "Local",
        installed,
        "Opens in the Æther viewport",
        executable=Path(f"/games/{ident}/Run.exe"),
        window_title=f"Synthetic {ident} window",
    )


def launcher(installed=True):
    uri = "com.example.launcher://apps/x?action=launch" if installed else None
    return GameCard("delta", "Synthetic launcher title", "Launcher", installed, "Opens through the launcher", uri)


class Probes:
    """Records which probes the planner called, so the lazy order is checked too."""

    def __init__(self, windows=None, starting=False, running=()):
        self.windows, self.is_starting, self.running, self.calls = windows or {}, starting, set(running), []

    def window_of(self, card):
        self.calls.append(("window", card.id))
        return self.windows.get(card.id, 0)

    def starting(self):
        self.calls.append(("starting",))
        return self.is_starting

    def executable_running(self, name):
        self.calls.append(("running", name))
        return name.casefold() in self.running

    def plan(self, card, current=None, attached=None):
        return lp.plan_launch(
            card,
            current,
            window_of=self.window_of,
            attached_hwnd=attached,
            starting=self.starting,
            executable_running=self.executable_running,
        )


def test_uninstalled_or_unsupported_cards_do_nothing():
    probes = Probes()
    assert probes.plan(local("alpha", installed=False)).action == lp.IGNORE
    assert probes.plan(launcher(installed=False)).action == lp.IGNORE
    assert probes.plan(GameCard("bad", "Unnamed", "Needs attention", False, "", problem="x")).action == lp.IGNORE
    assert probes.calls == []


def test_launcher_card_hands_off_without_touching_windows_or_processes():
    probes = Probes()
    plan = probes.plan(launcher(), current=local("alpha"))
    assert plan.action == lp.HANDOFF and "not verified" in plan.message
    assert probes.calls == []
    assert lp.HANDOFF in lp.KEEPS_SELECTION


def test_switching_away_from_a_running_game_is_refused():
    probes = Probes(windows={"alpha": 11})
    plan = probes.plan(local("beta"), current=local("alpha"), attached=11)
    assert plan.action == lp.REFUSE_SWITCH and plan.message.startswith("Synthetic alpha is still running")
    assert probes.calls == [("window", "alpha")]


def test_switching_is_allowed_once_the_previous_game_closed():
    probes = Probes()
    assert probes.plan(local("beta"), current=local("alpha")).action == lp.START


def test_picking_the_hosted_game_only_refocuses_it():
    probes = Probes(windows={"alpha": 11})
    plan = probes.plan(local("alpha"), current=local("alpha"), attached=11)
    assert plan.action == lp.FOCUS_ATTACHED and "already running inside" in plan.message
    assert ("running", "Run.exe") not in probes.calls


def test_an_existing_verified_window_is_attached_not_relaunched():
    probes = Probes(windows={"alpha": 12}, running={"run.exe"})
    plan = probes.plan(local("alpha"), attached=None)
    assert plan.action == lp.ATTACH_EXISTING
    assert probes.calls == [("window", "alpha")]


def test_window_handle_change_attaches_the_new_window():
    probes = Probes(windows={"alpha": 13})
    assert probes.plan(local("alpha"), current=local("alpha"), attached=11).action == lp.ATTACH_EXISTING


def test_a_second_pick_while_starting_waits_instead_of_launching_again():
    probes = Probes(starting=True, running={"run.exe"})
    plan = probes.plan(local("alpha"), current=local("alpha"))
    assert plan.action == lp.WAIT_STARTING
    assert ("running", "Run.exe") not in probes.calls


def test_a_process_started_for_another_card_does_not_count_as_starting():
    probes = Probes(starting=True)
    assert probes.plan(local("beta"), current=local("alpha")).action == lp.START
    assert ("starting",) not in probes.calls


def test_same_executable_without_a_verified_window_is_not_duplicated():
    probes = Probes(running={"run.exe"})
    plan = probes.plan(local("alpha"))
    assert plan.action == lp.REFUSE_DUPLICATE and "No duplicate started" in plan.message


def test_nothing_running_starts_exactly_one_process():
    probes = Probes()
    plan = probes.plan(local("alpha"))
    assert plan.action == lp.START and plan.message == "Starting Synthetic alpha..."
    assert probes.calls == [("window", "alpha"), ("running", "Run.exe")]


@pytest.mark.parametrize(
    "action",
    [lp.FOCUS_ATTACHED, lp.ATTACH_EXISTING, lp.WAIT_STARTING, lp.REFUSE_DUPLICATE, lp.START],
)
def test_actions_that_select_the_card(action):
    assert action not in lp.KEEPS_SELECTION
