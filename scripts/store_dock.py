"""Games that open through the Epic Games Launcher, and the launcher itself, docked in the viewport.

The console asks Epic to start the game and never starts it directly. Epic may first need to update, repair or sign
in, so while a game is awaited Epic's own window is shown in the viewport; when the game's window appears it takes
over, however it was started. Æther never signs in to Epic and never touches the game's process, memory or files.

An anti-cheat may read a keyboard hook, a joined input queue or a restyled window as tampering. While a card from here
is selected, or a guarded game's window is open anywhere, the console therefore removes its hooks. The AI player, its
virtual pad and the recorder need more: play_mode must find that the game was started offline, before and during play.

No Win32 here: `win` is outside_view, or a stand-in in tests.
"""

import os
import time
from dataclasses import dataclass

from game_catalog import same_executable
from play_mode import online_reason
from window_watch import WindowRecord, WindowTracker

MIN_WINDOW = (300, 200)  # smaller ones are splash bars, tray helpers and notifications
CLOSED_AFTER_S = 15.0  # launchers and guarded games restart themselves: no window and no process for this long
RUNNING_EVERY_S = 2.0
MODE_EVERY_S = 1.0
SLOW_AFTER_S = 60.0


@dataclass(frozen=True)
class Window:
    hwnd: int
    exe: str
    size: tuple  # as shown, or as it will be once restored
    minimized: bool = False


def owns(card, exe):
    """Is this the card's own program? The launcher's registered file may be one of several builds in its folder."""
    if any(same_executable(exe, known) for known in (card.window_exe, *card.window_also)):
        return True
    if not card.launcher or not exe:
        return False
    root = next((p for p in card.window_exe.parents if p.name.casefold() == "launcher"), card.window_exe.parent)
    exe = str(exe).replace("\\", "/").casefold()
    root = str(root).replace("\\", "/").casefold()
    return exe.startswith(root + "/") and exe.rsplit("/", 1)[-1] == card.window_exe.name.casefold()


def programs(card):
    return {path.name.casefold() for path in (card.window_exe, *card.window_also) if path}


def pick_window(windows, card):
    """The card's main window: the largest one its program shows, or None."""
    if not card.window_exe:
        return None
    mine = [w for w in windows if w.size[0] >= MIN_WINDOW[0] and w.size[1] >= MIN_WINDOW[1] and owns(card, w.exe)]
    return max(mine, key=lambda w: (w.size[0] * w.size[1], -w.hwnd), default=None)


def fit_box(room, outer, client, resizable, fill):
    """Where a window with its frame goes inside room (x, y, width, height), or None when it cannot fit.

    fill: take the whole room. Otherwise the picture keeps its shape and the frame is added around it.
    """
    x, y, room_w, room_h = room
    width, height = outer
    if resizable and fill:
        width, height = room_w, room_h
    elif resizable:
        frame_w, frame_h = outer[0] - client[0], outer[1] - client[1]
        scale = min((room_w - frame_w) / client[0], (room_h - frame_h) / client[1])
        width, height = round(client[0] * scale) + frame_w, round(client[1] * scale) + frame_h
    if width > room_w or height > room_h or min(width, height) <= 0:
        return None
    return x + (room_w - width) // 2, y + (room_h - height) // 2, width, height


def next_card(card, wanted, windows, cards):
    """Which card the viewport should show now: the awaited game, a game started from Epic, or Epic asking for help."""
    if card.launcher:
        started = [c for c in cards if c.window_exe and not c.launcher and pick_window(windows, c)]
        if started:
            return next((c for c in started if c == wanted), started[0])
        return card if pick_window(windows, card) or not wanted else wanted
    if pick_window(windows, card):
        return card
    for launcher in (c for c in cards if c.launcher and c.window_exe):
        window = pick_window(windows, launcher)
        if window and not window.minimized:
            return launcher
    return card


def waiting_line(card, seen, waited, running, launcher_running):
    """What the empty viewport says while there is no window to dock."""
    if card.launcher:
        if running:
            return f"{card.title} is in the tray. A game you start from it opens here; pick its card to show it."
        return f"Waiting for {card.title} to open."
    if running:
        return f"{card.title} is running. Waiting for its window."
    if seen:
        return f"{card.title} closed its window."
    if not launcher_running:
        return f"Waiting for Epic to open and start {card.title}."
    if waited < SLOW_AFTER_S:
        return f"Epic is starting {card.title}."
    return f"Epic has not started {card.title} yet. Pick the Epic Games Launcher card to see what it needs."


class StoreDock:
    """The console's side: called on the Tk thread from Console.refresh, five times a second."""

    def __init__(self, console, win, clock=time.monotonic):
        self.c, self.win, self.clock = console, win, clock
        self.cards = ()  # the library's cards; the console sets this whenever it loads them
        self.wanted = None  # the game Epic was asked for, until its window appears
        self.windows = ()
        self.card = None
        self.keys_text = self.presence = ""
        self.live = None  # the docked game's live state, only while its offline start is proven
        self.mode, self.mode_at = None, None  # why the AI must stay off, "" when it may play
        self.gone_since = None
        self._restart(None)

    def _restart(self, card):
        self.tracker = WindowTracker()  # the docked window's changes, so a recreation is not a disconnect
        self.card, self.since, self.seen, self.gone_since = card, self.clock(), False, None
        self.running, self.running_at, self.mode, self.mode_at = set(), None, None, None
        if self.c.hands_off:
            self.c.presence.set(self.presence)
            self._follow_live(None)

    def guard(self):
        """Hooks off while Epic or a guarded game could be affected; the AI only where an offline start is proven."""
        c = self.c
        guarded = [card for card in self.cards if card.anti_cheat and card.window_exe]
        selected = bool(c.game and c.game.launch_uri)
        self.windows = self.win.scan() if selected or guarded else ()
        off = selected or any(pick_window(self.windows, card) for card in guarded)
        if off == c.hands_off:
            if off:
                self._watch_mode()
            return
        c.hands_off = off
        c.log.append("hands_off", active=off)
        if off:
            c.stop_ai("AI stopped: an Epic game or launcher is open. You have control.")
            if c.ai_observing:
                c.stop_observing()
            c.stop_demo()
            if c.web and c.web.owner == "ai":
                c.web.take_over()
            if c.keygate:
                c.keygate.close()
                c.keygate = None
            c.keyboard_wants_console = False
            self.keys_text = c.keys_button.cget("text")
            c.keys_button.configure(text="Keyboard to game: ALWAYS", state="disabled")
            self.presence, self.mode, self.mode_at = c.presence.get(), None, None
        else:
            self._follow_live(None)
            c.presence.set(self.presence)
            c.keys_button.configure(text=self.keys_text, state="normal")
            c.install_keygate()

    def ai_block(self):
        """Why the AI player and the recorder may not run now, or "". Always looked up afresh."""
        c = self.c
        if not c.hands_off:
            return ""
        card = c.game
        window = pick_window(self.windows, card) if card and card.window_exe and not card.launcher else None
        for other in self.cards:
            guarded = pick_window(self.windows, other) if other.anti_cheat else None
            if guarded and guarded != window:
                return f"Close {other.title} first: the AI player stays off while it is open beside another game."
        if not window:
            return "The AI player needs a game in the viewport."
        if not card.anti_cheat:
            return ""
        playlist = self.live.online() if self.live else None
        reason = online_reason(self.win.read_start(window.hwnd, card.offline_switches), card.title, playlist)
        return reason + self._way_offline(card) if reason else ""

    def _way_offline(self, card):
        offline = next((x for x in self.cards if x.starts_offline and x.window_exe == card.window_exe), None)
        if not offline:
            return ""
        if card is offline:  # Epic was asked for it and did something else
            return " Quit it, then in Epic open the three dots beside the game and choose Launch without EAC."
        return f" To let the AI play, quit it and pick {offline.title}."

    def _watch_mode(self):
        """Once a second while a guarded game is docked: show the mode, and end the AI's turn if it is not offline."""
        c, now = self.c, self.clock()
        busy = c.ai_control or c.demo
        if not (busy or c.native) or (self.mode_at is not None and now - self.mode_at < MODE_EVERY_S):
            return
        self.mode_at, reason = now, self.ai_block()
        if reason != self.mode and c.game and c.game.window_exe and not c.game.launcher:
            c.log.append("play_mode", game=c.game.id, ai_allowed=not reason, reason=reason)
            c.presence.set("ONLINE OR UNKNOWN · YOU PLAY" if reason else "OFFLINE · AI PLAYER ALLOWED")
        self.mode = reason
        # an online playlist report must keep its source open: closing it would lose the report and let the AI back in
        if self.live is None or self.live.online() is None:
            self._follow_live(c.game if c.native and not reason else None)
        if reason and busy:
            c.stop_ai(f"{reason} You have control.")
            c.stop_demo()

    def facts(self):
        """One line of the game's own live data for the AI player, or ""."""
        return self.live.brief() if self.live else ""

    def live_state(self):
        return self.live.read() if self.live else None

    def _follow_live(self, card):
        name = card.live_state if card and card.window_exe else None
        if name and not self.live:
            self.live = self.win.open_live(name)
        elif not name and self.live:
            self.live.close()
            self.live = None
            self.c.live_panel.hide()

    def open(self, card):
        """The player picked this card: hooks off first, then hand the link to Windows."""
        self.guard()
        self._restart(card)
        self.wanted = None if card.launcher else card
        try:
            os.startfile(card.launch_uri)
            self.c.log.append("launcher_handoff", game=card.id, launcher=card.platform)
        except OSError as err:
            self.wanted, self.c.game = None, None
            self.c.line.set(f"Could not open {card.title}: {err}")

    def leave(self):
        """Put a docked window back as an ordinary one, so no switch leaves it stuck over the console."""
        view = self.c.native
        if not isinstance(view, self.win.OutsideView):
            return
        self.c.native = None
        stop_capture = getattr(self.c, "_stop_capture", None)
        if stop_capture:
            stop_capture()
        unplug_pad = getattr(self.c, "_unplug_ai_pad", None)
        if unplug_pad:
            unplug_pad()
        self.c.aperture.place_forget()
        try:
            view.detach()
            view.hide()
        except OSError as err:
            self.c.log.append("window_release_failed", error=str(err))

    def _is_running(self, card):
        now = self.clock()
        if self.running_at is None or now - self.running_at >= RUNNING_EVERY_S:
            names = set().union(*(programs(c) for c in (*self.cards, self.card)))
            self.running, self.running_at = self.win.running(names), now
        return bool(programs(card) & self.running)

    def tick(self):
        c = self.c
        if c.game is not self.card:
            self._restart(c.game)
        card = next_card(c.game, self.wanted, self.windows, self.cards)
        if card is not c.game:
            c.log.append("store_window", was=c.game.id, now=card.id)
            self.leave()
            c.game = card
            self._restart(card)
        window = pick_window(self.windows, card)
        records = (
            [WindowRecord(window.hwnd, True, False, window.minimized, window.size[0] * window.size[1])]
            if window
            else []
        )
        events = self.tracker.observe_sweep(records)
        recreated = next((e for e in events if e[0] == "recreated"), None)
        if c.native and recreated:
            # the program replaced its window (a launcher handover, a mode switch): re-dock, do not disconnect
            c.stop("Game window changed; reattaching")
            c.log.append("store_window_redocked", game=card.id, hwnd=window.hwnd, was=recreated[1])
            self.leave()
        elif c.native and c.native.hwnd != (window.hwnd if window else None):
            c.stop("Game window disconnected")
            self.leave()
        try:
            if window and self.tracker.minimized:
                if c.native:
                    c.native.hide()
                if c.ai_control or c.player_bridge_active:
                    c.stop("Game minimized; controller output neutral")
                c.signal.set(f"{card.title} is minimized.")
            elif window:
                self._show(card, window)
            else:
                self._wait(card)
        except OSError as err:
            c.aperture.place_forget()
            c.signal.set(f"Windows did not let Æther move the {card.title} window: {err}")

    def _show(self, card, window):
        c = self.c
        self.seen, self.gone_since = True, None
        if card == self.wanted:
            self.wanted = None
        if not c.root.winfo_ismapped():
            return
        if c.console_covered():
            if c.native:
                c.native.hide()
            return
        if self.win.fills_monitor(window.hwnd):
            c.signal.set(f"{card.title} is full screen. Set its video mode to Windowed and it docks here.")
            return
        view = c.native or self.win.OutsideView(window.hwnd, c.root.winfo_id(), fill=card.launcher)
        if not view.place(*c.viewport_box()):
            view.detach()
            c.native = None
            c.signal.set(f"{card.title} is larger than the viewport. Pick a smaller resolution in its video settings.")
            return
        c.signal.set("")
        if self.live:
            c.live_panel.show(self.live.read())
        if c.native is None:
            c.native = view
            start_capture = getattr(c, "_start_capture", None)
            if start_capture:
                start_capture(window.hwnd)
            c.log.append("store_window_docked", game=card.id, hwnd=window.hwnd)
            c.line.set(f"{card.title} is docked.")
            c.root.after(700, c.take_control)

    def _wait(self, card):
        c, now = self.c, self.clock()
        running = self._is_running(card)
        epic = any(self._is_running(x) for x in self.cards if x.launcher and x.window_exe)
        c.signal.set(waiting_line(card, self.seen, now - self.since, running, epic))
        if running or not self.seen:
            self.gone_since = None
        elif self.gone_since is None:
            self.gone_since = now
        elif now - self.gone_since >= CLOSED_AFTER_S:
            c.game = self.wanted = None
            c.line.set(f"{card.title} closed.")
            c.log.append("store_game_closed", game=card.id)
