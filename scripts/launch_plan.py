"""What the Game Library does when the player picks a card. Pure decision, no Win32, Tk or processes.

ranger_console.launch_game performs the side effects; this module decides which one and the
player-facing line. Probes are callables so the console only pays for the Win32 window lookup and
the process scan when the decision actually reaches them, in the same order as before.
"""

from collections.abc import Callable
from dataclasses import dataclass

IGNORE = "ignore"  # not installed or nothing to launch
HANDOFF = "launcher_handoff"  # open the storefront link, then wait for the window to dock
REFUSE_SWITCH = "refuse_switch"  # another local game still has a verified window
FOCUS_ATTACHED = "focus_attached"  # this game is already hosted in the viewport
ATTACH_EXISTING = "attach_existing"  # a verified window exists; refresh() will embed it
WAIT_STARTING = "wait_starting"  # the process this console started has not shown a window yet
REFUSE_DUPLICATE = "refuse_duplicate"  # same executable name runs, but its window is not verified
START = "start"  # start one new process

# Every action except these makes the picked card the selected game.
KEEPS_SELECTION = frozenset({IGNORE, REFUSE_SWITCH})


@dataclass(frozen=True)
class LaunchPlan:
    action: str
    message: str | None = None


def plan_launch(
    card,
    current,
    *,
    window_of: Callable[[object], int],
    attached_hwnd: int | None,
    starting: Callable[[], bool],
    executable_running: Callable[[str], bool],
) -> LaunchPlan:
    """Decide the launch outcome for ``card`` while ``current`` is the selected game (or None).

    window_of(card) returns a verified window handle for a card or 0. starting() reports whether
    the process this console launched for ``current`` is still alive. executable_running(name)
    reports whether any process has that executable file name.
    """

    def started(store_card):
        return any(executable_running(path.name) for path in (store_card.window_exe, *store_card.window_also))

    if not card.installed:
        return LaunchPlan(IGNORE)
    if not card.executable and not card.launch_uri:
        return LaunchPlan(IGNORE)
    if current and current.id != card.id and not current.launcher:  # a launcher only steps aside
        if window_of(current):
            return LaunchPlan(REFUSE_SWITCH, f"{current.title} is still running. Close it before switching games.")
        if current.launch_uri and started(current):
            return LaunchPlan(REFUSE_SWITCH, f"{current.title} is still starting. Close it before switching games.")
    hwnd = window_of(card)
    if hwnd:
        if attached_hwnd == hwnd:
            return LaunchPlan(FOCUS_ATTACHED, f"{card.title} is already running inside Æther.")
        return LaunchPlan(ATTACH_EXISTING, f"Found the running {card.title} window. Attaching now.")
    if card.launch_uri:
        if not card.launcher and started(card):
            return LaunchPlan(WAIT_STARTING, f"{card.title} is already running. Waiting for its window.")
        return LaunchPlan(
            HANDOFF, f"Opening {card.title}..." if card.launcher else f"Asked Epic to start {card.title}."
        )
    if current == card and starting():
        return LaunchPlan(WAIT_STARTING, f"{card.title} is starting. Waiting for its game window.")
    # A game started with options shares its program (Python) with others; its own lock stops a second copy.
    if not card.arguments and executable_running(card.executable.name):
        return LaunchPlan(
            REFUSE_DUPLICATE, f"{card.title} is already running, but its window wasn't found. No duplicate started."
        )
    return LaunchPlan(START, f"Starting {card.title}...")
