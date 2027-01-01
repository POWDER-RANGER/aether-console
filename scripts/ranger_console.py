"""Local Windows companion for an externally launched, windowed game."""

import ctypes as ct
import math
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes as wt
from dataclasses import replace
from pathlib import Path

import ai_pad
import ai_skills
import bot_memory
import companion_knowledge
import control_channel
import cradle_brain
import demo_memory
import dock_fit
import game_capture
import launch_plan
import llama_server
import outside_view
import pad_arbiter
import pad_light
import pad_turn_kit
import prrex_brain
import psutil
import retro_shelf
import run_log
import supervised_step as step
import window_watch
from ai_browser import Browser
from ai_player import DEFAULT_GOAL, RADAR_NOTE, AIPlayer, route_hint
from audio_guard import AudioWatch
from controller_overlay import ControllerOverlay, ObservedOutput
from controller_profiles import attached_gamepads, resolve_layout
from game_catalog import local_catalog, retro_cards, same_executable
from kbm_overlay import KeyboardMouseOverlay
from live_panel import LivePanel
from native_view import (
    DockedView,
    FullScreen,
    KeyGate,
    NativeView,
    client_size,
    process_of,
    show_cursor,
    take_foreground,
    user,
)
from pad_gestures import MAX_GAP, Hold, PadGestures, PsDebounce
from PIL import ImageGrab
from raw_kbm import PhysicalKeyboardMouse
from raw_pad import PhysicalPad
from store_dock import StoreDock, pick_window
from touch_pointer import cursor_delta, in_handover_corner, tap_is_click

from aether.control.adapters import VGamepadAdapter
from aether.control.governor import Governor
from aether.control.intent import GamepadFrame, IntentPacket, Source
from aether.control.intent_log import IntentLog
from aether.control.motor import MotorModel
from aether.control.pad_turn import PadTurn
from aether.control.player import PlayerInputLoop, is_neutral
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch


def controls_for(game, pad):
    """Buttons and walking from the game's own mgs.cfg, otherwise the profile. The source is logged by the caller."""
    executable = getattr(game, "executable", None) if game else None
    folder = Path(executable).parent if executable else None
    buttons, hat = ai_pad.read_game(folder) if folder else ({}, False)
    if buttons:
        return buttons, "hat" if hat else "stick", "mgs.cfg"
    walk = "hat" if pad.one_controller else "stick"
    return dict(pad.buttons), walk, "profile"


LIVE = Path(__file__).resolve().parent.parent / "agent-eval" / "live"
sys.path.insert(0, str(LIVE))  # botlink and directives are pure standard-library modules
import botlink  # noqa: E402
import directives  # noqa: E402

BASE = Path(os.environ["LOCALAPPDATA"]) / "AetherGameCompanion"
# A child window is never the foreground window, so an embedded game gets no pad and no sound: dock by default.
DOCK = "--reparent" not in sys.argv
BOT_MODE = "--bot" in sys.argv  # legacy runner; blocked until its controller-only Governor path exists
LIVE_BOT_READY = False  # agent_runner currently sends keyboard input and bypasses the Governor
INK, PANEL, ACCENT, LIGHT = "#150809", "#2a1317", "#d9a9ad", "#e9e3d9"
PANEL_ALT, LINE = "#37191f", "#4a2a30"
MUTED, FOCUS = "#b3a6a0", "#f2c230"
STOP_BG, STOP_FG = "#c7303a", "#ffffff"
user.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
user.ClipCursor.argtypes = (ct.c_void_p,)
user.FindWindowW.restype = wt.HWND
user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
_game_hwnd, _game_key = None, None


def fit_work_area(root):
    area = wt.RECT()
    if not user.SystemParametersInfoW(0x0030, 0, ct.byref(area), 0):
        area.left, area.top, area.right, area.bottom = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    work_w, work_h = area.right - area.left, area.bottom - area.top
    width, height = max(360, work_w - 32), max(300, work_h - 50)
    x = area.left + max(0, (work_w - width) // 2)
    y = area.top + max(0, (work_h - height - 22) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.minsize(min(width, 720), min(height, 540))


def bind_button_enter(button):
    def activate(_event):
        if button.cget("state") != "disabled":
            button.invoke()
        return "break"

    button.bind("<Return>", activate)
    button.bind("<KP_Enter>", activate)


def target(card):
    global _game_hwnd, _game_key
    if card and card.window_exe:  # opened through a launcher: found by its program alone
        window = pick_window(outside_view.scan(), card)
        return window.hwnd if window else 0
    if not card or not card.executable or not card.window_title:
        return 0
    if _game_key != card.id:
        _game_hwnd, _game_key = None, card.id
    hwnd = _game_hwnd if _game_hwnd and user.IsWindow(_game_hwnd) else user.FindWindowW(None, card.window_title)
    if not hwnd:
        _game_hwnd = None
        return 0
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    try:
        running = psutil.Process(pid.value).exe()
        if any(same_executable(running, path) for path in (card.executable, *card.window_also)):
            _game_hwnd = hwnd
            return hwnd
    except psutil.Error:
        pass
    _game_hwnd = None
    return 0


def requested_game(argv):
    """The game named with --game=<id>, or None. Opening the console never starts a game by itself."""
    name = next((a.partition("=")[2] for a in argv if a.startswith("--game=")), None) or None
    return None if name == "__aether_library_only__" else name  # the launcher's "library only"


# the reasons for stopping the AI that are a person taking over, not a timeout, fault or shutdown
HUMAN_STOPS = {
    "STOP",
    "Player takeover",
    "Player handed back control",
    "You took control: your input.",
    "You took control back.",
}


class Console:
    def __init__(self, root):
        self.root = root
        self.game = None
        self.library = None
        self.library_button = None
        self.game_process = None
        self.launch_seen = False
        self.pending_step = None
        self.step_until = 0.0
        self.gov = None
        self.ai = self.ai_gov = self.ai_server = self.game_focused = None
        self.pad_turn = PadTurn()  # tells a game that keeps its first controller when to read the AI's
        self.cradle = None  # a cradle_brain.CradleBrain while the player has Cradle turned on
        self.cradle_stage = ""  # the last of its stages shown
        self.prrex = None  # a prrex_brain.PrrexBrain while the player has PR-REX turned on
        self.prrex_stage = ""  # the last of its stages shown
        self.ai_goal = ""  # typed as "goal: ..."; empty means the game pack's opening objective
        self.ai_moves_logged = 0
        self.ai_observing = ""  # why the player took over, while the AI watches
        self.ai_observed_window = None  # the game that takeover happened in
        self.demo = None  # a run_log.RunLog while the player's own play is being recorded
        self.ai_control = False
        self.native = None
        self.watcher = None  # window_watch.WindowWatcher while a direct game is docked; identity is the process
        self.watcher_minimized = False
        self.watcher_gap_since = None  # when the tracked process last had no window (a recreation gap)
        self.capture = None  # game_capture.GameCapture while a game is docked
        self.arbiter = None  # pad_arbiter.PadArbiter while the AI pad exists: one pad, two drivers
        self.hands_off = False  # an Epic game or launcher is open: no hooks, and the AI asks store.ai_block()
        self.store = StoreDock(self, outside_view)
        self.overlay = None
        self.observed = None
        self.physical = None
        self.player_loop = None
        self.player_bridge_active = False
        self.player_seq = 0
        self.controller_map = None
        self.gestures = PadGestures()
        self.knowledge = {}
        self.reference_facts = {}
        self.companion_requested = False
        self.runner = None  # the live agent process, when Hand Back started one
        self.runner_log = None
        self.closing = False
        self.control = None  # loopback control channel, started by the entry point
        self.close_deadline = 0.0
        self.last_owner_error = None
        # Determine the player-facing model before creating our own virtual pad.
        self.layout_override = next(
            (arg.partition("=")[2] for arg in sys.argv if arg.startswith("--controller-layout=")), None
        )
        self.layout = resolve_layout(attached_gamepads(), self.layout_override)
        self.run = BASE / "runs" / str(time.time_ns())
        self.run.mkdir(parents=True)
        self.log = IntentLog(self.run / "events.jsonl")
        self.link = botlink.BotLink(self.run / "bot")
        root.title("Æther Console")
        root.configure(bg=INK)
        fit_work_area(root)
        root.update_idletasks()
        self.full = FullScreen(user.GetAncestor(root.winfo_id(), 2))  # keeps the window the docked game is tied to
        self.full.set(True)
        root.bind("<F11>", lambda _: self.full.toggle())
        self.line = tk.StringVar(value="Choose a game from the library. Player control is active.")
        self.signal = tk.StringVar(value="Looking for game window")
        self.presence = tk.StringVar(
            value=(
                "BOT PLAY BLOCKED · KEYBOARD PATH"
                if BOT_MODE and not LIVE_BOT_READY
                else "EXPERIMENTAL RUNNER · READY"
                if BOT_MODE
                else "GUIDE ONLY · PLAY ROUTINE NOT IMPLEMENTED"
            )
        )
        self.driver = tk.StringVar(value="CONTROL · PLAYER")
        self.output = tk.StringVar(value="GAME OUTPUT · NEUTRAL")
        self.controller_status = tk.StringVar(value="CONTROLLER · CHECKING")
        self.hold_hint = tk.StringVar(value="")
        header = tk.Frame(root, bg=INK)
        header.pack(fill="x", padx=16, pady=(4, 4))
        self.label(header, "ÆTHER", ACCENT, ("Segoe UI", 12, "bold")).pack(side="left")
        tk.Label(
            header,
            text="GAME COMPANION  /  POWDER RANGER",
            bg=INK,
            fg=LIGHT,
            font=("Segoe UI", 12, "bold"),
        ).pack(side="left", padx=(14, 0))
        tk.Label(
            header,
            text="LOCAL SESSION",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=8,
            highlightthickness=1,
            highlightbackground=LINE,
        ).pack(side="right")
        tk.Label(
            header,
            textvariable=self.controller_status,
            bg=PANEL,
            fg=LIGHT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=8,
            highlightthickness=1,
            highlightbackground=LINE,
        ).pack(side="right", padx=(0, 8))
        # Always on screen, including while the game is docked. The button row below can be squeezed by the overlays.
        self.header_stop = tk.Button(
            header,
            text="STOP",
            command=self.emergency_stop,
            bg=STOP_BG,
            fg=STOP_FG,
            activebackground=FOCUS,
            activeforeground=INK,
            relief="flat",
            font=("Segoe UI", 12, "bold"),
            padx=16,
            pady=6,
            borderwidth=0,
        )
        self.header_stop.pack(side="right", padx=(0, 8))
        dock = tk.Frame(root, bg=PANEL)
        dock.pack(side="bottom", fill="x")
        panel = tk.Frame(dock, bg=INK)
        self.viewport = tk.Frame(root, bg=INK, highlightthickness=1, highlightbackground=LINE)
        self.viewport.pack(fill="both", expand=True, padx=4, pady=(0, 2))
        self.signal_label = tk.Label(
            self.viewport,
            bg=INK,
            fg=LIGHT,
            textvariable=self.signal,
            font=("Segoe UI", 12),
            padx=18,
            pady=18,
        )
        self.signal_label.place(relx=0.5, rely=0.5, anchor="center")
        self.aperture = tk.Frame(self.viewport, bg=INK, borderwidth=0, highlightthickness=0)
        bar = tk.Frame(panel, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        bar.pack(fill="x")
        self.label(bar, "PR-REX", ACCENT).pack(side="left", padx=(12, 6), pady=2)
        tk.Label(bar, textvariable=self.presence, bg=PANEL, fg=LIGHT, padx=6, font=("Segoe UI", 9, "bold")).pack(
            side="left", pady=2
        )
        for value in (self.driver, self.output, self.hold_hint):
            tk.Label(bar, textvariable=value, bg=PANEL, fg=MUTED, padx=10, font=("Segoe UI", 9)).pack(
                side="left", pady=2
            )
        controls = tk.Frame(panel, bg=INK)
        controls.pack(fill="x", padx=10, pady=(4, 2))
        # STOP and Exit are packed first so a narrow button row cannot clip them.
        for name, action in [
            ("STOP", self.emergency_stop),
            ("Exit", self.close),
            ("Game Library", self.toggle_library),
            ("Take Control", self.take_control),
            ("Controller Map", self.show_controller_map),
            ("Hand Back", self.hand_back if BOT_MODE and LIVE_BOT_READY else None),
            ("Ask for Tip", lambda: self.answer("tip")),
            ("Pause Demo", self.pause_demo if BOT_MODE and LIVE_BOT_READY else None),
            ("Replay Last Move", None),
        ]:
            is_stop = name == "STOP"
            is_primary = name == "Hand Back"
            is_disabled = action is None
            button = tk.Button(
                controls,
                text=name,
                command=action,
                state="normal" if action else "disabled",
                bg=(
                    STOP_BG
                    if is_stop
                    else ACCENT
                    if is_primary and not is_disabled
                    else PANEL_ALT
                    if name == "Take Control" and not is_disabled
                    else PANEL
                ),
                fg=STOP_FG if is_stop else INK if is_primary and not is_disabled else MUTED if is_disabled else LIGHT,
                activebackground=FOCUS,
                activeforeground=INK,
                disabledforeground=MUTED,
                relief="flat",
                highlightthickness=2,
                highlightbackground=LINE,
                highlightcolor=FOCUS,
                font=("Segoe UI", 12 if is_stop else 10, "bold"),
                height=1,
                padx=12,
                pady=6,
                borderwidth=0,
            )
            bind_button_enter(button)
            if name == "Game Library":
                self.library_button = button
            if name == "STOP":
                self.stop_button = button
                button.pack(side="right", padx=3)
            elif name == "Exit":
                button.pack(side="right", padx=3)
            else:
                button.pack(side="left", padx=3)
        tk.Label(
            panel,
            textvariable=self.line,
            bg=INK,
            fg=LIGHT,
            anchor="w",
            wraplength=1400,
            font=("Segoe UI", 10),
        ).pack(fill="x", padx=16)
        row = tk.Frame(panel, bg=PANEL, highlightthickness=1, highlightbackground=LINE)
        row.pack(fill="x", padx=10, pady=(0, 4))
        self.label(row, "ASK POWDER RANGER", LIGHT).pack(side="left", padx=10, pady=2)
        self.entry = tk.Entry(
            row,
            bg=INK,
            fg=LIGHT,
            insertbackground=FOCUS,
            relief="flat",
            font=("Segoe UI", 12),
            highlightthickness=2,
            highlightbackground=LINE,
            highlightcolor=FOCUS,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=4, pady=2, ipady=3)
        send_hint = self.label(row, "ENTER  ↵", ACCENT)
        send_hint.pack(side="right", padx=10, pady=2)
        send_hint.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.entry.bind("<Return>", self.submit)
        self.entry.bind("<FocusIn>", lambda _: self.pause_for_composer())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:

            def focused():
                hwnd = target(self.game)
                if not (hwnd and self.native and self.native.hwnd == hwnd and self.library is None):
                    return False
                if DOCK:
                    return self.native.has_focus()
                return user.GetForegroundWindow() == user.GetAncestor(self.root.winfo_id(), 2)

            self.game_focused = focused
            self.output_kind = "ds4" if "--ds4" in sys.argv else "x360"
            if not (BOT_MODE and LIVE_BOT_READY) and "--developer-input-check" not in sys.argv:
                raise LookupError  # the player's own pad goes straight to the game
            adapter = VGamepadAdapter(kind=self.output_kind)
            if "--story-keys" in sys.argv:
                self.log.append("legacy_keyboard_output_refused", reason="controller-only input policy")
            self.observed = ObservedOutput(adapter)
            self.gov = Governor(GovernorConfig(), MotorModel(), self.observed, self.log, KillSwitch(), focused)
            self.stop("Player control at startup")
        except LookupError:
            self.log.append("virtual_pad_off", reason="player drives the game directly")
        except Exception as err:
            self.line.set(f"Controller output unavailable: {err}")
            self.output.set(step.output_unavailable(err))  # stays after the library replaces the line above
            self.log.append("output_error", error=str(err))
        try:
            self.overlay = ControllerOverlay(dock, self.layout)
            self.overlay.canvas.pack(side="right", padx=8)
        except (OSError, tk.TclError) as err:
            self.log.append("overlay_unavailable", error=str(err))
        try:
            self.kbm_overlay = KeyboardMouseOverlay(dock)
            self.kbm_overlay.canvas.pack(side="right", padx=8)
        except (OSError, tk.TclError) as err:
            self.kbm_overlay = None
            self.log.append("kbm_overlay_unavailable", error=str(err))
        self.touch_overlay = None  # the finger is drawn on the controller picture, not in a separate panel
        panel.pack(side="left", fill="both", expand=True)
        self.live_panel = LivePanel(dock, bar, panel, PANEL, LIGHT)
        self.prev_buttons, self.ps_down = frozenset(), False
        self.pad_hooked = True  # PS toggles: hooked drives the game, unhooked leaves keyboard and mouse
        self.light_sequence = 0
        self.light_shown = None
        self.was_front = False
        self.ps_since, self.keys_to_game, self.keygate = None, False, None
        self.ps_tap_gate = PsDebounce()
        try:
            self.kbm = PhysicalKeyboardMouse()
            self.log.append("keyboard_mouse_listener", ready=True)
        except (OSError, RuntimeError) as err:
            self.kbm = None
            self.log.append("keyboard_mouse_unavailable", error=str(err))
        self.last_point, self.click_since = None, None
        self.corner = Hold()
        self.travel = []
        self.web = self.web_view = None
        self.web_takeover = False
        self.keyboard_wants_console = False
        self.install_keygate()
        self.audio_watch = AudioWatch(BASE / "audio-device.json")  # a USB pad must not take the sound
        self.root.after(1000, self.report_audio)
        root.bind_all("<ButtonPress-1>", lambda e: getattr(e.widget, "focus_force", lambda: None)(), add="+")
        self.keys_button = tk.Button(
            bar,
            text="Keyboard to game: OFF",
            command=self.toggle_keys,
            bg=PANEL_ALT,
            fg=LIGHT,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        self.keys_button.pack(side="right", padx=6)
        self.brain_button = tk.Button(
            bar,
            text="AI brain: BUILT-IN",
            command=self.toggle_brain,
            bg=PANEL_ALT,
            fg=LIGHT,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        self.brain_button.pack(side="right", padx=6)
        self.web_driver_button = tk.Button(
            bar,
            text="Hand browser to AI",
            command=self.toggle_web_driver,
            bg=PANEL_ALT,
            fg=LIGHT,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        self.web_button = tk.Button(
            bar,
            text="Browser",
            command=self.toggle_web,
            bg=PANEL_ALT,
            fg=LIGHT,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
        )
        self.web_button.pack(side="right", padx=6)
        self.draw_controller()
        try:
            root.update_idletasks()
            host = user.GetAncestor(root.winfo_id(), 2)
            self.physical = PhysicalPad(host)
            self.player_loop = PlayerInputLoop(self.physical, self.send_player_frame)
            self.update_controller_status()
            self.log.append("physical_gesture_listener", dualsense_detected=bool(self.physical.handle))
        except OSError as err:
            self.physical = None
            self.controller_status.set("CONTROLLER · INPUT UNAVAILABLE")
            self.log.append("physical_gestures_unavailable", error=str(err))
        self.root.after(20, self.poll_physical)
        if self.gov and "--developer-input-check" in sys.argv:
            tk.Button(bar, text="Demo: one step right", command=self.demo_step, bg=PANEL, fg=LIGHT).pack(
                side="right", padx=6
            )
        self.refresh()
        self.root.after(8, self.player_tick)
        self.root.after_idle(self.open_library)
        auto = requested_game(sys.argv)  # nothing starts a game unless the player asks for it
        if auto:
            self.root.after(600, self.autolaunch, auto)
        if BOT_MODE and LIVE_BOT_READY:
            self.root.after(300, self.poll_bot)

    def install_keygate(self):
        try:
            self.keygate = KeyGate(self.blocks_keys, self.mouse_used)
        except OSError as err:
            self.log.append("key_gate_unavailable", error=str(err))

    @staticmethod
    def label(parent, text, color, font=("Segoe UI", 10, "bold")):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=font)

    def update_controller_status(self, now=None):
        """Connected means reports are arriving, not only that Windows lists a DualSense."""
        now = time.monotonic() if now is None else now
        pad = self.physical
        if not (pad and pad.handle):
            text = "NO CONTROLLER · KEYBOARD AND MOUSE"
        elif pad.heard is None or now - pad.heard > 2:
            text = "DUALSENSE LISTED · NO INPUT · PRESS PS OR USE USB"
        else:
            text = "CONTROLLER · DUALSENSE CONNECTED"
        if getattr(self, "kbm", None) and pad and pad.handle:
            text = f"{text} · KEYBOARD AND MOUSE"
        self.controller_status.set(text)

    def show_controller_map(self):
        if self.controller_map and self.controller_map.winfo_exists():
            self.close_map()
            return
        if DOCK and self.native:
            self.native.hide()  # the game would cover the map
        win = self.controller_map = tk.Toplevel(self.root)
        win.title("Æther · Controller Map")
        win.configure(bg=INK)
        win.transient(self.root)
        win.geometry("760x620")
        win.minsize(620, 480)
        win.protocol("WM_DELETE_WINDOW", self.close_map)
        win.bind("<Escape>", lambda _: self.close_map())
        tk.Button(
            win,
            text="Close (Esc or ○)",
            command=self.close_map,
            bg=PANEL_ALT,
            fg=LIGHT,
            relief="flat",
            font=("Segoe UI", 10, "bold"),
            padx=14,
            pady=6,
        ).pack(side="bottom", pady=10)
        win.after(100, win.focus_force)

        self.label(win, "DUALSENSE INPUT MAP", ACCENT, ("Segoe UI", 15, "bold")).pack(anchor="w", padx=22, pady=(20, 4))
        detected = bool(self.physical and self.physical.handle)
        state = "CONNECTED · local HID input" if detected else "NOT DETECTED · pair in Windows Bluetooth settings"
        tk.Label(
            win,
            text=f"Wireless and USB DualSense reports are read locally. {state}.",
            bg=INK,
            fg=LIGHT,
            anchor="w",
            justify="left",
            wraplength=710,
            font=("Segoe UI", 10),
        ).pack(fill="x", padx=22, pady=(0, 16))

        virtual = "Virtual DS4" if getattr(self, "output_kind", "x360") == "ds4" else "Virtual Xbox 360"
        headings = ("PHYSICAL DUALSENSE", "ÆTHER CONTROL", virtual.upper())
        table = tk.Frame(win, bg=LINE, padx=1, pady=1)
        table.pack(fill="both", expand=True, padx=22)
        for column, heading in enumerate(headings):
            tk.Label(
                table,
                text=heading,
                bg=PANEL_ALT,
                fg=ACCENT,
                anchor="w",
                padx=10,
                pady=9,
                font=("Segoe UI", 9, "bold"),
            ).grid(row=0, column=column, sticky="nsew", padx=(0, 1), pady=(0, 1))
        rows = (
            ("Left stick", "Left stick axes", "Left stick axes"),
            ("Right stick", "Right stick axes", "Right stick axes"),
            ("D-pad", "D-pad directions", "D-pad directions"),
            ("Cross", "SOUTH", "A / Cross"),
            ("Circle", "EAST", "B / Circle"),
            ("Square", "WEST", "X / Square"),
            ("Triangle", "NORTH", "Y / Triangle"),
            ("L1 / R1", "Shoulder buttons", "LB / RB"),
            ("L2 / R2", "Analog triggers", "LT / RT"),
            ("L3 / R3", "Stick clicks", "LS / RS clicks"),
            ("Options / Create", "START / BACK", "Start / Back"),
            ("Touchpad / PS hold", "Console gestures", "Reserved from game output"),
        )
        for row_index, values in enumerate(rows, start=1):
            shade = PANEL if row_index % 2 else INK
            for column, value in enumerate(values):
                tk.Label(
                    table,
                    text=value,
                    bg=shade,
                    fg=LIGHT if column != 1 else MUTED,
                    anchor="w",
                    padx=10,
                    pady=8,
                    font=("Segoe UI", 9),
                ).grid(row=row_index, column=column, sticky="nsew", padx=(0, 1), pady=(0, 1))
        for column in range(3):
            table.grid_columnconfigure(column, weight=(2 if column == 0 else 3 if column == 1 else 3))

        note = (
            "Player input is forwarded as Source.PLAYER through Æther's Governor to the selected virtual pad. "
            "Use Take Control to arm it; output is neutral unless the game is focused. Bluetooth pairing is done "
            "in Windows. Per-game rebinding and stick calibration are not implemented yet."
        )
        tk.Label(
            win,
            text=note,
            bg=PANEL,
            fg=MUTED,
            justify="left",
            anchor="w",
            wraplength=710,
            padx=14,
            pady=12,
            font=("Segoe UI", 9),
        ).pack(fill="x", padx=22, pady=14)

    def send_player_frame(self, frame, claims=()):
        if not self.gov or not self.player_bridge_active or not self.native or not self.gov.focus():
            return
        self.player_seq += 1
        packet = IntentPacket(
            seq=self.player_seq,
            source=Source.PLAYER,
            created_at=time.monotonic(),
            ttl_ms=100,
            frames=(frame,),
            frame_dt_ms=1000 / 120,
            producer="aether-console-player",
            claims=tuple(claims),
            note="Physical DualSense input",
        )
        self.gov.handle("intent", packet.to_dict())

    def player_tick(self):
        if self.closing:
            return
        try:
            if self.player_bridge_active:
                if not self.native or not self.gov or not self.gov.focus():
                    self.stop("Game focus lost; controller output neutral")
                elif not self.step_until and not self.companion_requested:
                    if self.player_loop:
                        self.player_loop.poll()
                    frame = self.gov.tick()
                    state = ", ".join(sorted(frame.buttons))
                    if (
                        not state
                        and max(abs(frame.lx), abs(frame.ly), abs(frame.rx), abs(frame.ry)) < 0.03
                        and frame.lt < 0.03
                        and frame.rt < 0.03
                    ):
                        state = "NEUTRAL"
                    elif not state:
                        state = "STICK / TRIGGER INPUT"
                    self.output.set(f"GAME OUTPUT · {state}")
                    self.draw_controller()
        except Exception as err:
            self.log.append("physical_controller_output_error", error=str(err))
            self.stop("Controller output fault")
        finally:
            if not self.closing:
                self.root.after(8, self.player_tick)

    def stop(self, reason, preserve_owner=False):
        self.stop_ai(reason)
        self.player_bridge_active = False
        self.pending_step = None
        self.step_until = 0.0
        self.gestures.reset()
        self.hold_hint.set("")
        self.last_owner_error = None
        if self.gov:
            self.gov.handle("halt", {"reason": reason})
            self.output.set("GAME OUTPUT · NEUTRAL")
        if not preserve_owner:
            self.companion_requested = False
            try:
                self.link.set_owner(botlink.PLAYER)
            except OSError as err:
                self.last_owner_error = str(err)
                self.log.append("bot_owner_write_failed", error=self.last_owner_error)
        self.driver.set("CONTROL · BOT PAUSED" if self.companion_requested else "CONTROL · PLAYER")
        self.draw_controller()
        self.line.set(f"{reason}. Output is neutral.")
        self.log.append("workbench_halt", reason=reason)

    def autolaunch(self, game_id):
        """--game=<id>: launch that catalog card straight into the viewport (no standalone window)."""
        try:
            card = next(c for c in (*local_catalog(), *retro_cards()) if c.id == game_id)
        except (StopIteration, OSError, ValueError, KeyError, TypeError) as err:
            self.line.set(f"Could not find game {game_id!r} in the library: {err}")
            return
        self.launch_game(card)

    def dock_size(self, source_size):
        """Fill the viewport as far as the game's own aspect ratio permits."""
        source_w, source_h = source_size
        room_w = max(self.viewport.winfo_width() - 8, 160)
        room_h = max(self.viewport.winfo_height() - 8, 120)
        return dock_fit.fit_in(room_w, room_h, source_w, source_h)

    def take_control(self):
        self.stop("Player takeover")
        hwnd = target(self.game)
        if not self.gov and self.native and hwnd and self.native.hwnd == hwnd and self.game_up():
            self.native.request_focus()
            self.driver.set("CONTROL · PLAYER / DIRECT")
            self.output.set("YOUR CONTROLLER → GAME")
            self.line.set(
                "Epic is docked: use your mouse, keyboard or touchpad. PS opens the library."
                if self.game.launcher
                else "Your DualSense drives the game directly. PS opens the library."
            )
            return
        if not self.native or not hwnd or self.native.hwnd != hwnd or not self.gov:
            self.line.set("Open a game in the console before taking controller control.")
            return
        self.native.request_focus()
        self.await_player_focus(hwnd, time.monotonic() + step.FOCUS_WAIT_S)

    def await_player_focus(self, hwnd, deadline):
        if target(self.game) != hwnd or not self.native or self.native.hwnd != hwnd or time.monotonic() > deadline:
            self.stop("Controller takeover could not confirm game focus")
            return
        if not self.gov.focus():
            self.native.request_focus()
            self.root.after(round(step.FOCUS_RETRY_S * 1000), self.await_player_focus, hwnd, deadline)
            return
        self.gov.handle("resume", {})
        self.player_bridge_active = True
        self.driver.set("CONTROL · PLAYER / WIRELESS PAD")
        self.line.set("Player control ready. DualSense input now passes through Æther's Governor to the virtual pad.")

    def pause_demo(self):
        self.take_control()
        self.line.set("Demo paused. Player control is active; output is neutral.")

    def emergency_stop(self):
        # Halt this console's Governor first; then ask a separate runner to release and exit.
        stop_error = None
        if self.game and self.game.arguments:
            retro_shelf.ask("stop")  # it also stops by itself: pressing STOP takes the focus away from it
        self.stop("STOP")
        owner_error = self.last_owner_error
        if self.runner_alive():
            try:
                self.link.request_stop()
            except OSError as err:
                stop_error = str(err)
                self.log.append("bot_stop_request_failed", error=stop_error)
        if stop_error and owner_error:
            self.line.set(
                "STOP: console output is neutral, but both the runner stop request and player ownership update "
                "failed. Close this console to force the runner to exit."
            )
        elif stop_error:
            self.line.set(
                "STOP: console output is neutral. The runner stop signal could not be written; "
                "it should remain paused under player control."
            )
        elif owner_error:
            self.line.set("STOP: console output is neutral; the runner exit request was sent, but owner update failed.")
        else:
            self.line.set("STOP: player control active; companion output is neutral.")

    def runner_alive(self):
        return bool(self.runner and self.runner.poll() is None)

    def start_runner(self):
        """Start the live agent against the embedded game. It pauses itself whenever the player owns control."""
        self.link.clear_stop_request()
        host = user.GetAncestor(self.root.winfo_id(), 2)
        cmd = [sys.executable, "-u", str(LIVE / "agent_runner.py"), str(self.native.hwnd), "--target", "embedded",
               "--host", str(host), "--ctl", str(self.link.root), "--cap-s", "1200"]  # fmt: skip
        self.runner_log = (self.run / "agent_runner.log").open("a", encoding="utf-8")
        self.runner = subprocess.Popen(cmd, cwd=LIVE, stdout=self.runner_log, stderr=subprocess.STDOUT)
        self.log.append("bot_runner_started", pid=self.runner.pid)

    def poll_bot(self):
        try:
            if self.runner and self.runner.poll() is not None:
                code = self.runner.returncode
                self.runner = None
                self.link.set_owner(botlink.PLAYER)
                self.companion_requested = False
                self.driver.set("CONTROL · PLAYER")
                last = self.link.status().get("line", "")
                self.line.set(f"The bot run ended (exit {code}). {last} You have control.")
                self.log.append("bot_runner_ended", exit=code)
            elif self.runner_alive():
                status = self.link.status()
                owner = self.link.owner()
                self.driver.set("CONTROL · BOT" if owner == botlink.BOT else "CONTROL · PLAYER (BOT PAUSED)")
                if status.get("line"):
                    self.line.set("Bot: " + status["line"])
        finally:
            if not self.closing:
                self.root.after(300, self.poll_bot)

    def hand_back(self):
        if BOT_MODE:
            if not LIVE_BOT_READY:
                self.link.set_owner(botlink.PLAYER)
                self.line.set(
                    "Autonomous play is blocked: the current runner sends keyboard input outside the Governor. "
                    "The controller-only path is not implemented yet."
                )
                return
            if not self.native:
                self.line.set("Open a game in the console before handing back.")
                return
            self.stop("Player handed back control", preserve_owner=True)
            self.companion_requested = True
            self.link.set_owner(botlink.BOT)
            self.native.request_focus()
            self.driver.set("CONTROL · BOT")
            if not self.runner_alive():
                self.start_runner()
            self.line.set("Control handed back. The bot is driving; type an instruction below to steer it.")
            self.log.append("controller_authority", owner="bot_runner")
            return
        if not self.native or not self.observed or not self.observed.available:
            self.line.set("Open a game with controller output available before handing back.")
            return
        self.stop("Player handed back control")
        self.companion_requested = True
        self.driver.set("CONTROL · PLAYER")
        self.line.set("Guide only. Output stays neutral; no autonomous play routine is ready.")
        self.log.append("controller_authority", owner="companion_ready")

    def pause_for_composer(self):
        if BOT_MODE and self.runner_alive():
            self.line.set("Typing: the bot waits, sends nothing, and resumes when you press Enter.")
            return
        if self.player_bridge_active:
            return  # typing is the keyboard's job; the controller stays with the game
        self.stop("Companion input paused", preserve_owner=True)

    def poll_physical(self):
        if self.closing:
            return
        p = self.physical
        try:
            if getattr(self, "kbm", None):
                self.kbm.read()
            if not p:
                self.barge_in()
                self.draw_controller()
                return
            if p.refresh():
                self.gestures.reset()
                new_layout = resolve_layout(attached_gamepads(), self.layout_override)
                self.update_controller_status()
                if new_layout != self.layout:
                    self.layout = new_layout
                    if self.overlay:
                        self.overlay.layout = new_layout
                        self.overlay.last = None
                        self.draw_controller()
            host = user.GetAncestor(self.root.winfo_id(), 2)
            active = bool(self.native and self.native.has_focus()) or user.GetForegroundWindow() == host
            if not active:
                self.gestures.reset()
                p.samples.clear()
                self.ps_since = None
                self.ps_tap_gate.reset()
            if self.native:
                user.ClipCursor(None)  # the game may never keep the mouse
                if not self.hands_off:
                    show_cursor(self.native.hwnd)  # nor hide it
            now = time.monotonic()
            self.update_controller_status(now)
            while p.samples:
                at, touch, guide = p.samples.popleft()
                self.ps_down = guide
                if self.ps_tap_gate.sample(at, guide):
                    self.ps_tap()
                self.touch_click(touch, at, host)
                if now - at > MAX_GAP:
                    self.gestures.reset()
                    self.corner = Hold()
                    continue
                self.ai_gesture(at, touch and active, p.point)
                player_driving = not (self.companion_requested or self.step_until)
                for event in self.gestures.sample(
                    at, False, guide, player_driving, active
                ):  # the pad hold is ai_gesture
                    self.log.append("physical_gesture", action=event)
                    if event == "take_control":
                        self.take_control()
                    elif event == "hand_back":
                        self.hand_back()
                    elif event == "ask":
                        self.pause_for_composer()
                        self.entry.focus_force()
                        self.line.set("Ask Powder Ranger Bot. Enter sends.")
            if getattr(self, "arbiter", None):
                human = p.read() if self.pad_hooked else None
                if human is None and getattr(self, "kbm", None) and self.kbm.state.deliberate:
                    human = self.kbm.state.frame()  # no pad: keyboard and mouse drive the session pad
                self.arbiter.offer_human(human)  # the latch first: the player answers before anything else runs
            self.hold_unhooked_pad()
            self.barge_in()
            self.draw_controller()
            if self.keyboard_wants_console:
                self.keyboard_wants_console = False
                take_foreground(host)
                self.root.focus_force()
            self.navigate(p, host)
            self.pad_returns_to_game(p, host)
            self.touch_pointer(p, host)
            progress = self.gestures.progress(now)
            if self.corner.start is not None:
                left = max(1, math.ceil(self.corner.duration - (now - self.corner.start)))
                self.hold_hint.set(f"{'Take control back' if self.ai_control else 'Hand to AI'}: {left}s")
            elif not progress:
                self.hold_hint.set("")
            else:
                action, fraction = progress
                name, total = {"take_control": ("Take control", 3), "hand_back": ("Hand back", 5), "ask": ("Ask", 3)}[
                    action
                ]
                self.hold_hint.set(f"{name}: {max(1, math.ceil(total * (1 - fraction)))}s")
        finally:
            if not self.closing:
                self.root.after(20, self.poll_physical)

    def game_up(self):
        return bool(self.native and self.library is None and self.controller_map is None and self.web is None)

    def ps_tap(self):
        """PS hooks the controller to the game, or releases it so keyboard and mouse can play."""
        self.log.append("physical_gesture", action="ps_tap")
        if self.library is not None:
            self.close_library()
        if self.ai_control:
            self.stop_ai("You took control: PS.")
        self.set_hooked(not self.pad_hooked)

    def set_hooked(self, hooked):
        self.pad_hooked = bool(hooked)
        if self.pad_hooked:
            if self.keys_to_game:
                self.toggle_keys()
            if self.native and self.game_up():
                self.native.request_focus()
            self.driver.set("CONTROLLER · HOOKED")
            self.line.set("Controller hooked. Its input goes to the game window. PS releases it.")
        else:
            if not self.keys_to_game:
                self.toggle_keys()
            self.driver.set("CONTROLLER · UNHOOKED")
            self.line.set("Controller unhooked. Keyboard to game is on. PS hooks the controller again.")
        self.log.append("pad_hook", hooked=self.pad_hooked)
        self.show_light()

    def hold_unhooked_pad(self):
        """While unhooked, the game reads neutral from the pad-turn switch instead of the player's pad."""
        if self.pad_hooked or self.ai_control or not self.native:
            return
        try:
            self.pad_turn.ai(GamepadFrame.neutral(), process_of(self.native.hwnd))
        except OSError as err:
            self.log.append("pad_unhook_failed", error=str(err))

    def show_light(self):
        pad = self.physical
        if not pad or not pad.handle:
            return
        colour = pad_light.AI if self.ai_control else pad_light.HOOKED if self.pad_hooked else pad_light.UNHOOKED
        if colour == self.light_shown:
            return
        self.light_sequence = (self.light_sequence + 1) & 0x0F
        if pad_light.set_lightbar(pad.handle, colour, self.light_sequence):
            self.light_shown = colour
        elif self.light_shown != "failed":
            self.light_shown = "failed"
            self.log.append("lightbar_unavailable", colour=list(colour))

    # -- the built-in browser ---------------------------------------------

    def toggle_web(self):
        if self.web:
            self.close_web()
            return
        self.close_map()
        self.close_library()
        self.line.set("Opening the browser...")
        self.root.update_idletasks()
        profile = Path(os.environ["LOCALAPPDATA"]) / "AetherGameCompanion" / "browser-profile"
        try:
            self.web = Browser(profile, on_owner=self.web_owner)
        except OSError as err:
            self.line.set(f"Browser failed to open: {err}")
            return
        if self.native and (DOCK or self.hands_off):
            self.native.hide()
        self.web_button.configure(text="Close Browser")
        self.web_driver_button.pack(side="right", padx=6)
        self.attach_web(time.monotonic() + 10)

    def attach_web(self, deadline):
        if not self.web:
            return
        found = []

        @ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def visit(hwnd, _):
            if user.IsWindowVisible(hwnd) and process_of(hwnd) == self.web.process.pid:
                found.append(hwnd)
            return True

        user.EnumWindows(visit, 0)
        if found:
            self.web_view = DockedView(found[0], self.root.winfo_id())
            self.web_owner(self.web.owner)
        elif time.monotonic() < deadline:
            self.root.after(200, self.attach_web, deadline)
        else:
            self.close_web()
            self.line.set("The browser window did not appear.")

    def place_web(self):
        if not self.web:
            return
        if self.web.process.poll() is not None:
            self.close_web()
        elif self.web_view:
            if self.web_takeover:
                self.web_takeover = False
                self.web.take_over()
            host = user.GetAncestor(self.root.winfo_id(), 2)
            if user.IsIconic(host) or self.library is not None or self.controller_map is not None:
                self.web_view.hide()
            else:
                v = self.viewport
                self.web_view.place(v.winfo_rootx(), v.winfo_rooty(), v.winfo_width(), v.winfo_height())

    def close_web(self):
        if not self.web:
            return
        web, self.web, self.web_view = self.web, None, None
        web.close()
        self.web_button.configure(text="Browser")
        self.web_driver_button.pack_forget()
        self.line.set("Browser closed.")

    def toggle_web_driver(self):
        if self.web and self.web.owner != "ai" and self.hands_off:
            self.line.set("Close the Epic game first: the AI's browser needs the keyboard hook to give way to you.")
        elif self.web:
            self.web.take_over() if self.web.owner == "ai" else self.web.hand_to_ai()

    def web_owner(self, owner):
        ai = owner == "ai"
        self.web_driver_button.configure(text="Take browser back" if ai else "Hand browser to AI")
        self.driver.set("BROWSER · AI HAS CONTROL" if ai else "BROWSER · YOU HAVE CONTROL")
        self.line.set("Click or type in the browser to take over." if ai else "The browser is yours.")
        self.log.append("browser_driver", owner=owner)

    def player_on_web(self):
        """Hook threads: real input only reaches here (the AI types through DevTools), so it means takeover."""
        if self.web_view and self.web.owner == "ai" and self.web_view.has_focus():
            self.web_takeover = True

    def mouse_used(self, click, x, y):
        """Hook thread. A click or a deliberate shake moves focus to the console; a nudge must not, because the
        game goes silent without focus. The game drags the cursor to its centre, so travel is measured from there."""
        if click:
            self.player_on_web()
        if not (self.game_up() and self.native.has_focus()):
            self.travel = []
            return
        rect = wt.RECT()
        user.GetWindowRect(self.native.hwnd, ct.byref(rect))
        on_game = rect.left <= x < rect.right and rect.top <= y < rect.bottom
        if self.game and self.game.arguments and on_game:
            return  # the retro window has its own switches to click, and never takes the mouse
        if on_game:
            return  # a click or move on the game is player input, the same way a pad press is
        now = time.monotonic()
        moved = abs(x - (rect.left + rect.right) // 2) + abs(y - (rect.top + rect.bottom) // 2)
        self.travel = [(t, d) for t, d in self.travel if now - t < 0.5] + [(now, min(moved, 200))]
        if click or sum(d for _, d in self.travel) > 1500:
            self.travel = []
            self.keyboard_wants_console = True

    def close_map(self):
        if self.controller_map is not None:
            self.controller_map.destroy()
            self.controller_map = None
            if self.game_up():
                self.root.after(300, self.take_control)

    def pad_returns_to_game(self, pad, host):
        """Any pad input while the console is in front hands the game its focus back."""
        frame = pad.frame
        used = pad.handle and (frame.buttons or max(map(abs, (frame.lx, frame.ly, frame.rx, frame.ry))) > 0.5)
        typing = isinstance(self.root.focus_get(), tk.Entry)
        if used and self.pad_hooked and self.game_up() and not typing and user.GetForegroundWindow() == host:
            self.native.request_focus()

    def report_audio(self):
        while self.audio_watch.events:
            kind, details = self.audio_watch.events.popleft()
            self.log.append(kind, **details)
            if self.prrex:
                self.prrex.note_audio(kind, details)  # the planner hears what the guard did
            if kind == "audio_returned":
                self.line.set(f"The controller took the sound. Returned to {details['returned_to']}.")
        if not self.closing:
            self.root.after(1000, self.report_audio)

    def blocks_keys(self):
        """The game takes the controller only, unless keys are switched on or no controller is connected."""
        self.player_on_web()
        pad = self.physical
        block = bool(not self.keys_to_game and pad and pad.handle and self.game_up() and self.native.has_focus())
        if block and self.ai_control:
            return False  # while the AI plays, a key is a takeover; poll_physical lets it through after
        if block:  # a keyboard user means the console; this runs on the hook thread, so no Tk calls here
            self.keyboard_wants_console = True
        return block

    def toggle_keys(self):
        self.keys_to_game = not self.keys_to_game
        self.keys_button.configure(text=f"Keyboard to game: {'ON' if self.keys_to_game else 'OFF'}")

    def barge_in(self):
        """Any deliberate pad, keyboard or mouse input takes the game back from the AI; afterwards the AI only watches."""
        if self.ai_observing and (not self.native or self.native.hwnd != self.ai_observed_window):
            self.stop_observing()
        if not (self.ai_control or self.ai_observing) or not (self.game_focused and self.game_focused()):
            return
        pad = self.physical.read() if self.physical else None
        kbm = self.kbm.state if getattr(self, "kbm", None) else None
        pad_used = bool(pad) and not is_neutral(replace(pad, buttons=pad.buttons - {"TOUCHPAD"}), 0.35, 0.3)
        kbm_used = bool(kbm and kbm.deliberate)
        if not pad_used and not kbm_used:
            return
        if self.ai_control:
            self.stop_ai("You took control: your input.")
            if kbm_used and not self.keys_to_game:
                self.toggle_keys()  # the device that took over must be able to drive the game
        watched = pad if pad_used else (kbm.frame() if kbm_used else None)
        if watched:
            self.ai.observe_player(watched, self.ai_observing)

    def stop_observing(self):
        self.ai_observing = ""
        self.ai.forget_player()
        if self.ai.journal:
            self.ai.journal.close()
            self.ai.journal = None

    def ai_gesture(self, now, pressed, point):
        """Press and hold the pad's top-right corner: 3 s hands the game to the AI, 5 s takes it back."""
        corner = in_handover_corner(pressed, point)  # the pad is 1920 x 1080
        if not self.corner.sample(now, corner, "ai", 5 if self.ai_control else 3):
            return
        self.log.append("physical_gesture", action="ai_corner_hold")
        if self.ai_control:
            self.stop_ai("You took control back.")
            self.take_control()
        else:
            self.start_ai()

    # -- the AI player behind the handoff ----------------------------------

    def toggle_brain(self):
        """Who picks the AI's moves: the built-in model, PR-REX, or Cradle when the player turns one on. The
        button cycles BUILT-IN -> PR-REX -> CRADLE -> BUILT-IN. Either way they go through the Governor.
        Nothing starts until the game is handed over."""
        if self.ai_control:
            self.line.set("Take control back before changing the AI's brain.")
            return
        if self.prrex:  # PR-REX -> Cradle
            self.prrex.stop()
            self.prrex = None
            try:
                cradle_brain.places()
            except FileNotFoundError as err:
                self.line.set(f"Cradle can't run: {err}")
                self.log.append("cradle_refused", reason=str(err))
                self.brain_button.configure(text="AI brain: BUILT-IN")
                self.log.append("ai_brain", prrex=False, cradle=False)
                return
            self.cradle = cradle_brain.CradleBrain(self.cradle_facts, log=self.log.append)
        elif self.cradle:  # Cradle -> built-in
            self.cradle.stop()
            self.cradle = None
        else:  # built-in -> PR-REX
            try:
                prrex_brain.places()
            except FileNotFoundError as err:
                self.line.set(f"PR-REX can't run: {err}")
                self.log.append("prrex_refused", reason=str(err))
                return
            self.prrex = prrex_brain.PrrexBrain(self.cradle_facts, log=self.log.append)
        name = "PR-REX" if self.prrex else "CRADLE" if self.cradle else "BUILT-IN"
        self.brain_button.configure(text=f"AI brain: {name}")
        self.log.append("ai_brain", prrex=bool(self.prrex), cradle=bool(self.cradle))
        self.line.set(
            "PR-REX picks the AI's moves from the next handoff: the built-in model's reflexes, planned over by PR-REX itself."
            if self.prrex
            else "Cradle picks the AI's moves from the next handoff. It takes longer over each one."
            if self.cradle
            else "The built-in model picks the AI's moves."
        )

    def cradle_facts(self):
        """What the AI player knows beside the picture. Read on its worker thread, while it waits for the answer."""
        ai = self.ai
        return {
            "goal": ai.goal,
            "route": ai.route,
            "notes": "\n".join(text for text in (ai.notes, ai.live) if text),
            "player": "; ".join(ai.human),
            "effect": ai.history[-1][1] if ai.history and ai.last_move != "wait" else "",
            "radar_note": RADAR_NOTE.strip() if ai.saw_radar else "",
        }

    def start_ai(self):
        """A separate Governor and virtual pad, so the player's own pad never goes through either."""
        block = self.store.ai_block()  # a guarded game needs a proven offline start
        if block:
            self.log.append("ai_refused", reason=block)
            self.line.set(block)
            return
        if not (self.game_up() and self.game_focused):
            up = bool(self.game_up())
            self.log.append("ai_refused", reason="no game window", game_up=up, focus_check=bool(self.game_focused))
            self.line.set("Open a game before handing it to the AI.")
            return
        if self.game and self.game.arguments:  # a retro game brings its own AI player, with its own Governor
            retro_shelf.ask("ai")
            self.line.set("Asked the retro game to switch its AI player. Any button takes control back.")
            self.log.append("retro_ai_asked", game=self.game.id)
            return
        try:
            if not self.ai:
                pad = ObservedOutput(VGamepadAdapter(kind="x360"))
                self.arbiter = pad_arbiter.PadArbiter()
                self.ai_gov = Governor(
                    GovernorConfig(),
                    MotorModel(),
                    pad_arbiter.ArbiterOutput(pad, self.arbiter),
                    self.log,
                    KillSwitch(),
                    self.game_focused,
                )
                self.ai_server = llama_server.LlamaServer()
                self.ai = AIPlayer(self.ai_gov, self.game_picture, self.ai_server.decide)
            prrex, cradle = getattr(self, "prrex", None), getattr(self, "cradle", None)
            brain = prrex or cradle or self.ai_server
            self.ai.decide, self.ai.cancel = brain.decide, getattr(brain, "cancel", None)
            if cradle:
                cradle.built_in = self.ai_server
            if prrex:
                prrex.built_in = self.ai_server  # PR-REX's fast layer is the built-in brain
            skills = os.environ.get("AETHER_SKILLS") == "1" and not cradle and not prrex  # both plan their own moves
            self.ai.skills = ai_skills.SkillBook() if skills else None  # skeleton: it holds and hands back
            self.plug_ai_pad()
            pad = ai_pad.of(self.game)
            self.ai.buttons, self.ai.walk, source = controls_for(self.game, pad)
            self.ai.route_on = os.environ.get("AETHER_ROUTE_GUIDANCE") == "1"
            self.log.append(
                "ai_pad_source",
                source=source,
                buttons=self.ai.buttons,
                walk=self.ai.walk,
                route_guidance=self.ai.route_on,
            )
            self.native.request_focus()
            self.ai.goal, self.ai.route = self.current_goal(), self.current_route()
            mgs = bool(self.game and self.game.knowledge and "mgs1" in str(self.game.knowledge))
            self.ai.advise = demo_memory.advisor(runs=run_log.RUNS) if mgs else None
            self.ai.has_radar = mgs
            self.ai.memory = bot_memory.Memory(bot_memory.path_for(self.game))  # what its own runs found, per game
            if prrex:
                prrex.memory = self.ai.memory  # PR-REX folds finished runs back into this same store
            self.ai.facts = self.store.facts
            self.ai_observing = ""
            if self.ai.journal:
                self.ai.journal.close()
            live = self.store.live and self.store.live_state
            world, close, why = (
                run_log.open_world(self.native.hwnd) if mgs and self.native else (live, None, "not MGS1")
            )
            self.stop_demo()
            self.ai.journal = run_log.RunLog(self.ai.goal, world, close, note=why)
            self.ai.start()
        except Exception as err:
            self.log.append("ai_player_error", error=str(err))
            self.line.set(f"AI player could not start: {err}")
            return
        self.ai_control = True
        self.driver.set("CONTROL · AI PLAYER")
        self.line.set(f"AI has control. Goal: {self.ai.goal[:90]}  •  Touchpad 5 s or STOP takes it back.")
        deaf = pad.one_controller and not pad_turn_kit.ours(self.game.executable.with_name("dinput.dll"))
        if deaf:
            self.line.set(
                "AI has control, but this game listens only to the controller it found when it started, and its "
                "controller switch is not installed. Its moves will do nothing here. Touchpad 5 s or STOP takes it back."
            )
        self.log.append("ai_control", active=True, goal=self.ai.goal, switch_missing=deaf)
        if getattr(self, "arbiter", None):
            self.arbiter.grant()
        self.output.set("AI MOVE · LOADING MODEL (first time can take over a minute)")
        self.ai_tick()

    def plug_ai_pad(self):
        """Re-plug the session's one virtual pad if a disconnect took it off the PC."""
        out = self.ai_gov.adapter
        if not out.plugged:
            out.adapter = VGamepadAdapter(kind="x360")

    def start_demo(self):
        """Record the player's own play: reads the pad, the screen and the game, and sends nothing."""
        block = self.store.ai_block()
        if block:
            self.line.set(block)
            return
        if self.demo or self.ai_control or not (self.native and self.game_up() and self.physical):
            self.line.set("Open a game with your controller connected, and take control back, before recording.")
            return
        # a guarded game's memory is never read, offline or not
        world, close, why = (
            (self.store.live and self.store.live_state, None, "")
            if self.hands_off
            else run_log.open_world(self.native.hwnd)
        )
        self.demo = run_log.RunLog(self.current_goal(), world, close, note=why or "player demonstration")
        self.line.set("Recording your play while the game is in front. Type: stop recording")
        self.demo_tick()

    def demo_tick(self):
        if not self.demo or self.closing:
            return
        pad = self.physical.read()
        if pad and not self.ai_control and self.game_focused and self.game_focused():
            self.demo.demonstrate(self.game_picture(), pad)
        self.root.after(200, self.demo_tick)

    def stop_demo(self):
        if not self.demo:
            return
        self.demo.write("end", reason="recording stopped", samples=self.demo.screens)
        self.demo.close()
        self.line.set(f"Recorded {self.demo.screens} moments to {self.demo.folder}")
        self.demo = None

    def current_goal(self):
        if self.ai_goal:
            return self.ai_goal
        return DEFAULT_GOAL

    def current_route(self):
        """Route notes stay off unless AETHER_ROUTE_GUIDANCE=1. A typed goal goes without them."""
        if self.ai_goal or not self.game or os.environ.get("AETHER_ROUTE_GUIDANCE") != "1":
            return ""
        return route_hint(self.game.knowledge)

    def stop_ai(self, reason):
        if not self.ai_control:
            return
        self.ai_control = False
        human = reason in HUMAN_STOPS
        self.ai.stop(took_back=human)  # counts the takeover once
        self.ai.human_state = None
        # only a takeover is watched; its journal stays open for the player's inputs
        self.ai_observing = reason if human else ""
        self.ai_observed_window = self.native.hwnd if self.native else None
        self.ai_gov.adapter.give_back()
        self.ai_gov.handle("halt", {"reason": reason, "count": False})
        self.ai_gov.tick()  # one last frame: neutral, through the arbiter
        if getattr(self, "arbiter", None):
            self.arbiter.revoke(reason)  # the pad stays for the session; the arbiter holds it neutral
        self.driver.set("CONTROL · PLAYER / DIRECT")
        self.line.set(reason)
        self.log.append("ai_control", active=False, reason=reason)

    def _unplug_ai_pad(self):
        """Take the session's virtual pad off the PC: the game is gone, or the console is closing."""
        if getattr(self, "arbiter", None):
            self.arbiter.revoke("pad removed")
        if getattr(self, "ai_gov", None):
            try:
                self.ai_gov.adapter.unplug()
            except Exception as err:
                self.log.append("ai_pad_unplug_failed", error=str(err))

    def _start_capture(self, hwnd):
        self._stop_capture()
        self.capture = game_capture.GameCapture(hwnd)
        self.log.append("game_capture_backend", backend=self.capture.backend)

    def _stop_capture(self):
        if self.capture:
            self.capture.close()
            self.capture = None

    def game_picture(self):
        if self.capture is not None:
            try:
                image = self.capture.grab(self.native.hwnd)
            except Exception:  # capture must never take the AI's eyes out: the screen grab below still answers
                image = None
            if image is not None:
                return image
        rect = wt.RECT()
        user.GetWindowRect(self.native.hwnd, ct.byref(rect))
        return ImageGrab.grab((rect.left, rect.top, rect.right, rect.bottom), all_screens=True)

    def ai_tick(self):
        if not self.ai_control or self.closing:
            return
        try:
            if not self.ai.playing:
                self.stop_ai(f"AI stopped: {self.ai.error or 'its time ran out'}. You have control.")
                return
            if self.game_focused():
                self.ai.poll()
            else:
                self.ai_gov.motor.clear()  # no game in front: nothing held, nothing queued
            self.ai_gov.adapter.lend(self.pad_turn, process_of(self.native.hwnd))
            self.ai_gov.tick()
            cradle = getattr(self, "cradle", None)
            if cradle and cradle.stage != getattr(self, "cradle_stage", ""):
                self.cradle_stage = cradle.stage
                if self.cradle_stage:
                    self.output.set(f"CRADLE · {cradle_brain.STAGES.get(self.cradle_stage, self.cradle_stage)}")
            prrex = getattr(self, "prrex", None)
            if prrex and prrex.stage != getattr(self, "prrex_stage", ""):
                self.prrex_stage = prrex.stage
                if self.prrex_stage:
                    self.output.set(f"PR-REX · {prrex_brain.STAGES.get(self.prrex_stage, self.prrex_stage)}")
            if self.ai.moves_made != self.ai_moves_logged:
                self.ai_moves_logged = self.ai.moves_made
                effect = f" · {self.ai.effect}" if self.ai.effect else ""
                self.output.set(f"AI MOVE · {self.ai.last_move.upper()}{effect} · {self.ai.see}")
                self.log.append(
                    "ai_move",
                    move=self.ai.last_move,
                    progress=self.ai.progress,
                    see=self.ai.see,
                    radar=self.ai.saw_radar,
                    heard=self.ai_gov.adapter.heard,
                    effect=self.ai.effect,
                    route=self.ai.route_note,
                )
                if self.ai.route_note:
                    self.log.append(
                        "route_hint",
                        used=bool(self.ai.route and self.ai.route_note.startswith("measured")),
                        note=self.ai.route_note,
                    )
        except Exception as err:
            self.log.append("ai_player_error", error=str(err))
            self.stop_ai(f"AI stopped on an error: {err}. You have control.")
            return
        self.root.after(8, self.ai_tick)

    def pad_is_pointer(self, host):
        """The touchpad is a mouse while the console is in front. The game keeps the pad while it has focus."""
        if self.game and self.game.launcher and self.native and self.native.has_focus():
            return True  # Epic's window takes a mouse, not a pad
        if self.pad_hooked:
            return False  # hooked: the touchpad stays with the game, not the desktop pointer
        return user.GetForegroundWindow() == host or bool(self.native and self.native.has_focus())

    def touch_pointer(self, pad, host):
        point = pad.point if pad.handle else None
        last, self.last_point = self.last_point, point
        if not self.pad_is_pointer(host):
            return
        delta = cursor_delta(last, point)
        if not delta or delta == (0, 0):
            return
        at = wt.POINT()
        if user.GetCursorPos(ct.byref(at)):
            user.SetCursorPos(at.x + delta[0], at.y + delta[1])

    def touch_click(self, pressed, now, host):
        """A short touchpad press is a left click; a long one stays the existing hold gesture."""
        if pressed:
            self.click_since = self.click_since if self.click_since is not None else now
            return
        since, self.click_since = self.click_since, None
        point = self.physical.point if self.physical else None
        if in_handover_corner(True, point) and since is not None and now - since >= 0.8:
            return  # a corner hold is the AI handover, not a click
        if tap_is_click(since, now) and self.pad_is_pointer(host):
            user.mouse_event(0x0002, 0, 0, 0, 0)
            user.mouse_event(0x0004, 0, 0, 0, 0)

    def navigate(self, pad, host):
        """Drive the console's own buttons with the pad while the game does not have it."""
        buttons = pad.frame.buttons if pad.handle else frozenset()
        pressed, self.prev_buttons = buttons - self.prev_buttons, buttons
        if "EAST" in pressed and self.controller_map is not None:
            self.close_map()
            return
        if not pressed or self.game_up() or user.GetForegroundWindow() != host:
            return
        focus = self.root.focus_get()
        if focus is None or focus is self.root:
            self.library_button.focus_force()
            return
        if pressed & {"DPAD_RIGHT", "DPAD_DOWN"}:
            focus.tk_focusNext().focus_force()
        elif pressed & {"DPAD_LEFT", "DPAD_UP"}:
            focus.tk_focusPrev().focus_force()
        elif "SOUTH" in pressed and isinstance(focus, tk.Button):
            focus.invoke()
        elif "EAST" in pressed and self.library is not None:
            self.close_library()

    def submit(self, _):
        question = self.entry.get().strip()
        if question:
            self.entry.delete(0, "end")
            if question.casefold() in ("record", "stop recording"):
                self.start_demo() if question.casefold() == "record" else self.stop_demo()
            elif question.casefold().startswith("goal:"):
                self.ai_goal = question[5:].strip()[:300]
                self.log.append("ai_goal", goal=self.ai_goal)
                if self.ai:
                    self.ai.goal, self.ai.route = self.current_goal(), self.current_route()
                if self.prrex:
                    self.prrex.directive(self.ai_goal)  # the player's own words, straight to PR-REX's planner
                self.line.set(f"AI goal: {self.current_goal()}")
            elif BOT_MODE and self.runner_alive():
                self.instruct(question)
            else:
                self.answer(question)
        return "break"

    def instruct(self, text):
        """The context box drives the live bot: the line goes to the agent, and focus returns to the game so it
        can move again. A question still gets the companion's answer."""
        found = directives.parse(text)
        self.link.post(text)
        self.log.append("bot_instruction", text=text[:200], kinds=[d.kind for d in found])
        acks = " ".join(d.ack for d in found)
        if "?" in text or all(d.kind == "note" for d in found):
            reply = companion_knowledge.answer(text, self.game, self.topics(self.game), self.facts(self.game))
            acks = f"{acks} {reply}".strip()
        self.line.set(f"You: {text}  →  {acks}")
        if self.native and self.link.owner() == botlink.BOT:
            self.native.request_focus()

    def answer(self, question):
        self.line.set(companion_knowledge.answer(question, self.game, self.topics(self.game), self.facts(self.game)))

    def topics(self, card):
        """Load the selected profile's knowledge once; a bad file leaves the plain answers in place."""
        if not card or not card.knowledge:
            return ()
        if card.id not in self.knowledge:
            try:
                self.knowledge[card.id] = companion_knowledge.load_knowledge(card.knowledge)
                self.log.append("knowledge_loaded", game=card.id, stages=len(self.knowledge[card.id]))
            except (OSError, ValueError) as err:
                self.knowledge[card.id] = ()
                self.log.append("knowledge_unavailable", game=card.id, error=str(err))
        return self.knowledge[card.id]

    def facts(self, card):
        """Load the selected profile's area references once; a bad file is skipped and logged, the rest still load."""
        paths = card.references if card else ()
        if not paths:
            return ()
        if card.id not in self.reference_facts:
            loaded = []
            for path in paths:
                try:
                    facts = companion_knowledge.load_reference(path)
                    loaded.extend(facts)
                    self.log.append("reference_loaded", game=card.id, file=path.name, facts=len(facts))
                except (OSError, ValueError) as err:
                    self.log.append("reference_unavailable", game=card.id, file=path.name, error=str(err))
            self.reference_facts[card.id] = tuple(loaded)
        return self.reference_facts[card.id]

    def demo_step(self):
        hwnd = target(self.game)
        if self.step_until or not hwnd or not self.native or self.native.hwnd != hwnd:
            return
        token = object()
        self.pending_step = token
        self.native.request_focus()
        self.root.after(
            round(step.FIRST_FOCUS_CHECK_S * 1000), self.await_focus, hwnd, token, time.monotonic() + step.FOCUS_WAIT_S
        )

    def await_focus(self, hwnd, token, deadline):
        if self.pending_step is not token:
            return
        outcome = step.focus_outcome(time.monotonic(), deadline, target(self.game) == hwnd, self.gov.focus())
        if outcome == "abort":
            self.stop("Game focus unavailable")
            return
        if outcome == "retry":
            self.native.request_focus()
            self.root.after(round(step.FOCUS_RETRY_S * 1000), self.await_focus, hwnd, token, deadline)
            return
        self.pending_step = None
        now = time.monotonic()
        messages = step.step_messages(now)
        self.gov.handle(*messages[0])
        try:
            for message in messages[1:]:
                self.gov.handle(*message)
            self.step_until = now + step.STEP_WINDOW_S
            self.driver.set("CONTROL · COMPANION STEP")
            self.step_tick()
        except Exception:
            self.stop("Step fault")
            raise

    def step_tick(self):
        if not self.step_until:
            return
        if step.step_finished(time.monotonic(), self.step_until, self.gov.focus()):
            self.stop("Step ended")
            return
        try:
            frame = self.gov.tick()
            self.log.append(
                "step_output",
                buttons=sorted(frame.buttons),
                keys=sorted(getattr(self.gov.adapter, "keys_down", ())),
                adapter=self.gov.adapter.name,
            )
            self.output.set("GAME OUTPUT · DPAD RIGHT" if "DPAD_RIGHT" in frame.buttons else "GAME OUTPUT · NEUTRAL")
            self.draw_controller()
            self.root.after(round(step.TICK_S * 1000), self.step_tick)
        except Exception:
            self.stop("Output fault")
            raise

    def toggle_library(self):
        if self.library is not None:
            self.close_library()
        else:
            self.open_library()

    def close_library(self):
        if self.library is not None:
            self.library.destroy()
            self.library = None
            self.library_button.configure(text="Game Library")
            self.signal_label.place(relx=0.5, rely=0.5, anchor="center")
            if self.native:
                self.root.after(500, self.take_control)

    def open_library(self):
        if self.library is not None:
            return
        self.stop("Game Library")
        self.aperture.place_forget()
        if self.native and (DOCK or self.hands_off):
            self.native.hide()  # the docked game sits above the viewport: hide it while the library shows
        self.signal_label.place_forget()
        panel = self.library = tk.Frame(self.viewport, bg=INK)
        panel.place(relwidth=1, relheight=1)
        self.library_button.configure(text="Back to Game")
        self.label(panel, "GAME LIBRARY", ACCENT, ("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 3))
        tk.Label(
            panel,
            text="Installed on this PC  ·  Tab to browse, Enter to launch",
            bg=INK,
            fg=MUTED,
            anchor="w",
            font=("Segoe UI", 10),
        ).pack(fill="x", padx=16, pady=(0, 8))
        body = tk.Frame(panel, bg=INK)
        body.pack(fill="both", expand=True, padx=12)
        canvas = tk.Canvas(body, bg=INK, highlightthickness=0, takefocus=0)
        scroll = tk.Scrollbar(body, command=canvas.yview)
        canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        shelves = tk.Frame(canvas, bg=INK)
        placed = canvas.create_window(0, 0, anchor="nw", window=shelves)
        shelves.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(placed, width=e.width))
        try:
            cards = local_catalog()
        except (OSError, ValueError, KeyError, TypeError) as err:
            self.line.set(f"Game library failed to load: {err}")
            cards = ()
        try:
            cards = (*cards, *retro_cards())
        except (OSError, ValueError, KeyError, TypeError) as err:
            self.log.append("retro_shelf_error", error=str(err))
        self.store.cards = cards
        for shelf in dict.fromkeys(card.platform for card in cards):
            self.label(shelves, shelf, ACCENT).pack(anchor="w", padx=5, pady=(9, 4))
            for card in (item for item in cards if item.platform == shelf):
                row = tk.Frame(shelves, bg=PANEL, padx=14, pady=12, highlightthickness=1, highlightbackground=LINE)
                row.pack(fill="x", pady=(0, 7))
                info = tk.Frame(row, bg=PANEL)
                info.pack(side="left", fill="x", expand=True)
                self.label(info, card.title, LIGHT, ("Segoe UI", 11, "bold")).pack(anchor="w")
                text = card.problem or (
                    card.description if card.installed or card.get else "Not installed or path unavailable"
                )
                tk.Label(info, text=text, bg=PANEL, fg=MUTED, anchor="w", font=("Segoe UI", 10)).pack(fill="x")
                ready = card.installed and bool(card.executable or card.launch_uri)
                verb = "Open" if card.launcher else "Play"
                action = tk.Button(
                    row,
                    text=card.get or (verb if ready else "Unavailable"),
                    command=lambda selected=card: (self.get_retro if selected.get else self.launch_game)(selected),
                    state="normal" if ready or card.get else "disabled",
                    bg=PANEL_ALT,
                    fg=LIGHT,
                    activebackground=FOCUS,
                    activeforeground=INK,
                    disabledforeground=MUTED,
                    highlightthickness=3,
                    highlightbackground=LINE,
                    highlightcolor=FOCUS,
                    font=("Segoe UI", 10, "bold"),
                    padx=16,
                    pady=12,
                    relief="flat",
                    borderwidth=0,
                )
                bind_button_enter(action)
                action.pack(side="right")
                action.bind("<FocusIn>", lambda _, item=row: self.reveal_card(canvas, shelves, item))

        def wheel(e):
            canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
            return "break"

        def bind_wheel(widget):
            widget.bind("<MouseWheel>", wheel)
            for child in widget.winfo_children():
                bind_wheel(child)

        bind_wheel(body)

    def get_retro(self, card):
        """Download one free game because the player pressed its button. It is never started from here."""
        game = retro_shelf.load()[card.id.removeprefix("retro-")]
        self.line.set(f"Getting {card.title}...")
        outcome = []

        def work():
            try:
                retro_shelf.fetch(game)
                outcome.append(f"{card.title} is ready. Press Play to start it.")
            except (OSError, ValueError) as err:
                outcome.append(f"Could not get {card.title}: {err}")

        def watch():
            if self.closing:
                return
            if not outcome:
                self.root.after(200, watch)
                return
            self.log.append("retro_download", game=card.id, result=outcome[0])
            if self.library is not None:  # show the new Play button
                self.library.destroy()
                self.library = None
                self.open_library()
            self.line.set(outcome[0])

        threading.Thread(target=work, daemon=True).start()
        self.root.after(200, watch)

    @staticmethod
    def reveal_card(canvas, shelves, row):
        visible = canvas.winfo_height()
        total = shelves.winfo_height()
        top = canvas.canvasy(0)
        y = row.winfo_y()
        if y < top:
            canvas.yview_moveto(y / max(1, total))
        elif y + row.winfo_height() > top + visible:
            canvas.yview_moveto((y + row.winfo_height() - visible) / max(1, total))

    def launch_game(self, card):
        if card.launch_uri and self.gov:
            self.line.set("Restart Æther without its virtual controller before opening Epic games.")
            return
        plan = launch_plan.plan_launch(
            card,
            self.game,
            window_of=target,
            attached_hwnd=self.native.hwnd if self.native else None,
            starting=lambda: bool(self.game_process and self.game_process.poll() is None),
            executable_running=lambda name: any(
                (p.info["name"] or "").casefold() == name.casefold() for p in psutil.process_iter(["name"])
            ),
        )
        if plan.action != launch_plan.IGNORE:
            self.log.append("launch_plan", game=card.id, action=plan.action)
        if plan.action == launch_plan.IGNORE:
            return
        if plan.action == launch_plan.REFUSE_SWITCH:
            self.line.set(plan.message)
            return
        if self.game != card:
            self.game_process = None
            self.ai_goal = ""
            self.store.leave()
        self.game = card
        self.close_library()
        if plan.action == launch_plan.FOCUS_ATTACHED:
            self.native.request_focus()
        if plan.action != launch_plan.START:
            self.line.set(plan.message)
            if plan.action == launch_plan.HANDOFF:
                self.store.open(card)
            return
        try:
            self.launch_seen = False
            # Explorer starts it, so it is not in the console's process job and survives a console restart.
            options = "".join(f' "{option}"' for option in card.arguments)
            starter = self.run / "start_game.cmd"  # explorer alone would start it in system32
            starter.write_text(
                f'@echo off\nchcp 65001 >nul\nstart "" /d "{card.executable.parent}" "{card.executable}"{options}\n',
                encoding="utf-8",
            )
            subprocess.Popen(["explorer.exe", str(starter)])
            self.game_process = None
            self.log.append("game_launch", game=card.id, path=str(card.executable))
            self.line.set(plan.message)
        except OSError as err:
            self.line.set(f"Game launch failed: {err}")

    def console_covered(self):
        """Something of the console's own is shown where the docked window would be."""
        host = user.GetAncestor(self.root.winfo_id(), 2)
        return bool(user.IsIconic(host) or self.controller_map is not None or self.web)

    def viewport_box(self):
        v = self.viewport
        return v.winfo_rootx(), v.winfo_rooty(), v.winfo_width(), v.winfo_height()

    def _start_watcher(self, hwnd):
        self._stop_watcher()
        try:
            self.watcher = window_watch.WindowWatcher(process_of(hwnd))
            self.watcher.start()
        except OSError as err:  # watching is an addition: the title lookup below still works without it
            self.watcher = None
            self.log.append("window_watch_unavailable", error=str(err))

    def _stop_watcher(self):
        if self.watcher:
            self.watcher.stop()
            self.watcher = None
        self.watcher_minimized = False
        self.watcher_gap_since = None

    def _redock(self, old, new):
        """The game destroyed its window and opened another. Attach the new one to the same viewport."""
        view = self.native
        self.stop("Game window changed; reattaching")
        if view is not None:
            try:
                view.detach()
            except OSError as err:
                self.log.append("window_rebind_detach_failed", error=str(err))
        self.native = None
        self.aperture.place_forget()
        if user.IsWindow(new):
            self.native = DockedView(new, self.root.winfo_id())
            self.log.append("native_window_redocked", hwnd=new, was=old, owner=self.native.host)
            if self.capture:
                self.capture.set_hwnd(new)
            self.line.set(f"{self.game.title} is attached. Player has control.")
            self.root.after(700, self.take_control)

    def _poll_watcher(self):
        """Act on what the watcher saw since the last tick. True when it rebound the view: refresh is done."""
        watcher, view = self.watcher, self.native
        if not watcher or not view:
            return False
        for event in watcher.poll():
            if event[0] == "recreated":
                _, old, new = event
                self._redock(old, new)
                return True
            if event[0] == "minimized":
                self.watcher_minimized = event[1]
                if event[1]:
                    view.hide()  # its picture windows would otherwise stay over the desktop
                    if self.player_bridge_active or self.ai_control:
                        self.stop("Game minimized; controller output neutral")
        return False

    def refresh(self):
        self.place_web()
        if self.capture and not self.native:
            self._stop_capture()  # no docked game, no capture session
        self.store.guard()
        if self.library is not None:
            self.root.after(200, self.refresh)
            return
        hwnd = target(self.game)
        front = user.GetForegroundWindow() == user.GetAncestor(self.root.winfo_id(), 2)
        if front and not self.was_front and self.native and not self.player_bridge_active:
            self.root.after(300, self.take_control)  # coming back to the console gives the pad back to the game
        self.was_front = front or bool(self.native and self.native.has_focus())
        if self.game and self.game.window_exe:
            if self.watcher:
                self._stop_watcher()  # the watcher serves the direct path; the store re-scans for its window
            self.store.tick()
            self.root.after(200, self.refresh)
            return
        if self.game_process and not self.launch_seen:
            if hwnd:
                self.launch_seen = True
            elif self.game_process.poll() is not None:
                self.line.set(f"The game closed before opening a window (exit {self.game_process.returncode}).")
                self.game_process = None
        if self.watcher and self.native:
            if self._poll_watcher():
                self.root.after(200, self.refresh)
                return
            if self.watcher.hwnd:
                self.watcher_gap_since = None
                hwnd = self.watcher.hwnd  # the watcher, not the title, says which window the game has now
            elif not self.watcher.alive:
                self._stop_watcher()  # the process is gone: the disconnect below is the report
            elif self.watcher_gap_since is None:
                self.watcher_gap_since = time.monotonic()
                self.root.after(200, self.refresh)  # a recreation gap: no window yet, but the game lives
                return
            elif time.monotonic() - self.watcher_gap_since < 15:
                self.root.after(200, self.refresh)  # still in the gap (store_dock's closed-after bound)
                return
            else:
                self._stop_watcher()  # windowless for good: the disconnect below is the report
        if self.native and self.native.hwnd != hwnd:
            if hwnd and user.IsWindow(hwnd) and DOCK:
                self._redock(self.native.hwnd, hwnd)  # the game replaced its window; attach the new one
            else:
                self.stop("Game window disconnected")
                self._stop_watcher()
                self._stop_capture()
                self._unplug_ai_pad()
                self.native = None
                self.aperture.place_forget()
        try:
            if not hwnd:
                self.signal.set(
                    "Pick an installed game from Game Library"
                    if not self.game
                    else f"Waiting for {self.game.title} to open"
                )
            elif self.root.winfo_ismapped():
                if self.native is None and not user.IsWindowVisible(hwnd):
                    self.signal.set("Waiting for the game to show its window")
                elif user.IsIconic(hwnd) and self.native is None:
                    self.signal.set("Restore the game window to continue")
                else:
                    width, height = self.native.size if self.native else client_size(hwnd)
                    width, height = self.dock_size((width, height))
                    left = (self.viewport.winfo_width() - width) // 2
                    top = (self.viewport.winfo_height() - height) // 2
                    if min(left, top) < 0:
                        self.signal.set("Enlarge the console to fit the native game window")
                        self.aperture.place_configure(x=max(left, 0), y=max(top, 0), width=width, height=height)
                    else:
                        host = user.GetAncestor(self.root.winfo_id(), 2)
                        self.aperture.place(x=left, y=top, width=width, height=height)
                        if self.native is None:
                            self.aperture.update_idletasks()
                            if DOCK:
                                self.native = DockedView(hwnd, self.root.winfo_id())
                                self.log.append("native_window_docked", hwnd=hwnd, owner=self.native.host)
                                self._start_watcher(hwnd)
                                self._start_capture(hwnd)
                            else:
                                self.native = NativeView(hwnd, self.aperture.winfo_id())
                                self.log.append("native_window_embedded", hwnd=hwnd, parent=self.native.host)
                            self.line.set(f"{self.game.title} is attached. Player has control.")
                            self.root.after(700, self.take_control)
                        if DOCK and (
                            self.watcher_minimized or user.IsIconic(host) or self.controller_map is not None or self.web
                        ):
                            self.native.hide()
                        elif DOCK:
                            self.aperture.update_idletasks()
                            self.native.place(self.aperture.winfo_rootx(), self.aperture.winfo_rooty(), width, height)
                            shown = client_size(hwnd)
                            if abs(shown[0] - width) > 2 or abs(shown[1] - height) > 2:
                                if not getattr(self, "dock_scale_logged", False):
                                    self.dock_scale_logged = True
                                    self.log.append(
                                        "dock_scale",
                                        asked=[width, height],
                                        shown=list(shown),
                                        note="the game window did not take the fitted size",
                                    )
                        elif not DOCK:
                            self.native.place(width, height)
                        visible = bool(user.IsWindowVisible(hwnd))
                        self.signal.set("" if visible else "Game window is hidden. No companion input.")
        except (OSError, tk.TclError) as err:
            self.aperture.place_forget()
            self.signal.set(f"Game could not embed: {err}")
        # Only geometry is polled. The existing game renders independently of Tk.
        self.root.after(200, self.refresh)

    def draw_controller(self):
        if getattr(self, "kbm_overlay", None) and getattr(self, "kbm", None):
            self.kbm_overlay.render(self.kbm.state)
        if not self.overlay:
            return
        pad = self.physical
        frame = pad.frame if pad and pad.handle else GamepadFrame.neutral()
        if getattr(self, "ps_down", False):
            frame = GamepadFrame(
                lx=frame.lx,
                ly=frame.ly,
                rx=frame.rx,
                ry=frame.ry,
                lt=frame.lt,
                rt=frame.rt,
                buttons=frame.buttons | {"GUIDE"},
            )
        point = pad.point if pad and pad.handle else None
        pressed = bool(pad and pad.handle and getattr(pad, "touch_down", False))
        state = "AI" if self.ai_control else "HOOKED" if self.pad_hooked else "UNHOOKED"
        self.overlay.render(frame, state, point, pressed)
        self.show_light()

    def control_state(self):
        """What the control channel reports; read on the Tk thread."""
        game = self.game
        shown = ("line", "signal", "presence", "driver", "output", "controller_status", "hold_hint")
        return {
            "game": {"id": game.id, "title": game.title} if game else None,
            "game_window": self.native.hwnd if self.native else None,
            **{name: getattr(self, name).get() for name in shown},
            "owner": self.link.owner(),
            "runner_alive": self.runner_alive(),
            "library_open": self.library is not None,
            "controller_map_open": self.controller_map is not None,
            "hands_off": self.hands_off,
            "console_in_front": user.GetForegroundWindow() == user.GetAncestor(self.root.winfo_id(), 2),
            "closing": self.closing,
            "run": str(self.run),
        }

    def control_windows(self):
        game = None
        if self.native and not self.hands_off and target(self.game) == self.native.hwnd:
            game = next(iter(getattr(self.native, "proxies", {})), self.native.hwnd)
        return {"console": user.GetAncestor(self.root.winfo_id(), 2), "game": game}

    def control_ask(self, text):
        """Deliver text the way the composer does: the same submit path as typing it and pressing Enter."""
        saved = self.entry.get()
        self.pause_for_composer()
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.submit(None)
        if saved and not self.entry.get():
            self.entry.insert(0, saved)
        return self.line.get()

    def start_control(self):
        try:
            self.control = control_channel.ControlChannel(
                self.root,
                self.control_state,
                self.run / "events.jsonl",
                self.control_windows,
                self.log,
                ask=self.control_ask,
            )
            self.log.append("control_channel_started", port=self.control.port)
        except OSError as err:
            self.log.append("control_channel_unavailable", error=str(err))

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.stop("Console closed")
        if self.runner_alive():
            try:
                self.link.request_stop()
            except OSError as err:
                self.log.append("bot_stop_request_failed", error=str(err))
        self.close_deadline = time.monotonic() + 2.0
        self.finish_close()

    def finish_close(self):
        if self.runner_alive() and time.monotonic() < self.close_deadline:
            self.root.after(50, self.finish_close)
            return
        if self.runner_alive():
            self.runner.terminate()
            try:
                self.runner.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                self.runner.kill()
        try:
            if self.control:
                self.control.close()
            self.close_web()
            self.stop_ai("Console closing")
            if self.store.live:
                self.store.live.close()
            if self.ai and self.ai.journal:
                self.ai.journal.close()
            if self.cradle:
                self.cradle.stop()
            if self.prrex:
                self.prrex.stop()
            if self.ai_server:
                self.ai_server.stop()
            if self.keygate:
                self.keygate.close()
            self.audio_watch.close()
            if self.physical:
                self.physical.close()
        finally:
            self.detach_and_destroy()

    def detach_and_destroy(self):
        self._stop_watcher()
        self._stop_capture()
        self._unplug_ai_pad()
        try:
            if self.native and target(self.game) == self.native.hwnd:
                self.native.detach()
        finally:
            try:
                if self.runner_log:
                    self.runner_log.close()
                if self.gov:
                    self.gov.close()
                else:
                    self.log.close()
            finally:
                self.root.destroy()


if __name__ == "__main__":
    user.SetProcessDPIAware()
    app = tk.Tk()
    console = Console(app)
    console.start_control()
    app.mainloop()
