"""Local Windows companion for an externally launched, windowed game."""

import ctypes as ct
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes as wt
from pathlib import Path

import companion_knowledge
import launch_plan
import psutil
import supervised_step as step
from controller_overlay import ControllerOverlay, ObservedOutput
from controller_profiles import attached_gamepads, resolve_layout
from game_catalog import local_catalog, same_executable
from native_view import NativeView, bounds, client_size, user
from pad_gestures import MAX_GAP, PadGestures
from raw_pad import PhysicalPad

from aether.control.adapters import VGamepadAdapter
from aether.control.governor import Governor
from aether.control.intent import GamepadFrame
from aether.control.intent_log import IntentLog
from aether.control.kbm import KbmMapping, KeyboardMouseAdapter
from aether.control.motor import MotorModel
from aether.control.policy import GovernorConfig
from aether.control.safety import KillSwitch

BASE = Path(os.environ["LOCALAPPDATA"]) / "AetherGameCompanion"
INK, PANEL, MINT, LIGHT = "#090e10", "#172124", "#88e3b5", "#dce9e4"
user.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
user.FindWindowW.restype = wt.HWND
user.GetWindowThreadProcessId.argtypes = (wt.HWND, ct.POINTER(wt.DWORD))
_game_hwnd, _game_key = None, None


def fit_work_area(root):
    area = wt.RECT()
    if not user.SystemParametersInfoW(0x0030, 0, ct.byref(area), 0):
        area.left, area.top, area.right, area.bottom = 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
    work_w, work_h = area.right - area.left, area.bottom - area.top
    width, height = min(1000, max(360, work_w - 32)), min(810, max(300, work_h - 50))
    x = max(0, area.left) + max(0, (work_w - width) // 2)
    y = max(0, area.top) + max(0, (work_h - height - 22) // 2)
    root.geometry(f"{width}x{height}+{x}+{y}")
    root.minsize(min(width, 680), min(height, 500))


def bind_button_enter(button):
    def activate(_event):
        if button.cget("state") != "disabled":
            button.invoke()
        return "break"

    button.bind("<Return>", activate)
    button.bind("<KP_Enter>", activate)


def target(card):
    global _game_hwnd, _game_key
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
        if same_executable(psutil.Process(pid.value).exe(), card.executable):
            _game_hwnd = hwnd
            return hwnd
    except psutil.Error:
        pass
    _game_hwnd = None
    return 0


class Console:
    def __init__(self, root):
        self.root = root
        self.game = None
        self.library = None
        self.library_button = None
        self.game_process = None
        self.launch_seen = False
        self.stock_pool = ThreadPoolExecutor(max_workers=1)
        self.stock_future = None
        self.stock_last = None
        self.stock_confirmed = None
        self.stock_history = None
        self.stock_pending_label = None
        self.pending_step = None
        self.step_until = 0.0
        self.gov = None
        self.native = None
        self.overlay = None
        self.invalid_through = float("-inf")
        self.observed = None
        self.physical = None
        self.gestures = PadGestures()
        self.knowledge = {}
        self.companion_requested = False
        # Determine the player-facing model before creating our own virtual pad.
        self.layout_override = next(
            (arg.partition("=")[2] for arg in sys.argv if arg.startswith("--controller-layout=")), None
        )
        self.layout = resolve_layout(attached_gamepads(), self.layout_override)
        self.run = BASE / "runs" / str(time.time_ns())
        self.run.mkdir(parents=True)
        self.log = IntentLog(self.run / "events.jsonl")
        root.title("Æther | Ranger Console")
        root.configure(bg=INK)
        fit_work_area(root)
        self.line = tk.StringVar(value="Select an installed game.")
        self.signal = tk.StringVar(value="Looking for game window")
        self.driver = tk.StringVar(value="Driver unconfirmed")
        self.mode = tk.StringVar(value="Guide")
        self.overlay_position = tk.StringVar(value="HUD right")
        self.output = tk.StringVar(value="Output disconnected")
        self.hold_hint = tk.StringVar(value="")
        header = tk.Frame(root, bg=INK)
        header.pack(fill="x", padx=8, pady=3)
        self.label(header, "ÆTHER   /   PLAY", LIGHT).pack(side="left")
        self.stop_button = tk.Button(
            header, text="STOP", command=lambda: self.stop("STOP"), bg="#973a32", fg="white", padx=18, takefocus=True
        )
        bind_button_enter(self.stop_button)
        self.stop_button.pack(side="right")
        self.viewport = tk.Label(root, bg="#030606", fg=MINT, textvariable=self.signal, compound="center")
        self.viewport.pack(fill="both", expand=True, padx=4, pady=2)
        self.aperture = tk.Frame(self.viewport, bg="#010203", borderwidth=0, highlightthickness=0)
        bar = tk.Frame(root, bg=PANEL)
        bar.pack(fill="x")
        self.label(bar, "Companion", MINT).pack(side="left", padx=(8, 0))
        mode_button = tk.Button(bar, textvariable=self.mode, command=self.next_mode, bg=PANEL, fg=MINT)
        mode_button.pack(side="left", padx=5)
        bind_button_enter(mode_button)
        for value in (self.driver, self.output, self.hold_hint):
            tk.Label(bar, textvariable=value, bg=PANEL, fg=LIGHT, padx=8).pack(side="left")
        controls = tk.Frame(header, bg=INK)
        controls.pack(side="left", padx=6)
        for name, action in [
            ("Game Library", self.toggle_library),
            ("Take Control", lambda: self.stop("Player takeover")),
            ("Hand Back", self.hand_back),
            ("Ask for Tip", lambda: self.answer("tip")),
            ("HUD position", self.move_overlay),
        ]:
            button = tk.Button(
                controls,
                text=name,
                command=action,
                bg=PANEL,
                fg="white",
                relief="flat",
                highlightthickness=1,
                highlightcolor=MINT,
                padx=8,
            )
            bind_button_enter(button)
            if name == "Game Library":
                self.library_button = button
            button.pack(side="left", padx=2)
        tk.Label(root, textvariable=self.line, bg=INK, fg=LIGHT, anchor="w", wraplength=850).pack(fill="x", padx=12)
        row = tk.Frame(root, bg=PANEL)
        row.pack(fill="x", padx=6, pady=6)
        self.label(row, "Ask Powder Ranger Bot", LIGHT).pack(side="left", padx=6)
        self.entry = tk.Entry(row, bg=INK, fg="white", insertbackground=MINT, relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        send_hint = self.label(row, "Enter ↵", MINT)
        send_hint.pack(side="right", padx=6)
        send_hint.bind("<Button-1>", lambda _: self.entry.focus_set())
        self.entry.bind("<Return>", self.submit)
        self.entry.bind("<KP_Enter>", self.submit)
        self.entry.bind("<FocusIn>", lambda _: self.pause_for_composer())
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        try:

            def focused():
                hwnd = target(self.game)
                return bool(hwnd and self.native and self.native.hwnd == hwnd and self.native.has_focus())

            adapter = (
                KeyboardMouseAdapter(KbmMapping.from_dict({"DPAD_RIGHT": "RIGHT"}), focus=focused)
                if "--story-keys" in sys.argv
                else VGamepadAdapter(kind="ds4" if "--ds4" in sys.argv else "x360")
            )
            self.observed = ObservedOutput(adapter)
            self.gov = Governor(GovernorConfig(), MotorModel(), self.observed, self.log, KillSwitch(), focused)
            self.stop("Player control at startup")
        except Exception as err:
            self.line.set(f"Controller output unavailable: {err}")
            self.log.append("output_error", error=str(err))
        try:
            self.overlay = ControllerOverlay(root, self.layout)
        except (OSError, tk.TclError) as err:
            self.log.append("overlay_unavailable", error=str(err))
        try:
            root.update_idletasks()
            host = user.GetAncestor(root.winfo_id(), 2)
            self.physical = PhysicalPad(host)
            self.log.append("physical_gesture_listener", dualsense_detected=bool(self.physical.handle))
            self.root.after(20, self.poll_physical)
        except OSError as err:
            self.log.append("physical_gestures_unavailable", error=str(err))
        if self.gov and "--developer-input-check" in sys.argv:
            tk.Button(bar, text="Demo: one step right", command=self.demo_step, bg=PANEL, fg=LIGHT).pack(
                side="right", padx=6
            )
        self.refresh()
        self.root.after_idle(self.open_library)

    @staticmethod
    def label(parent, text, color):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=("Segoe UI", 10, "bold"))

    def next_mode(self):
        modes = ("Guide", "Demonstration", "Coaching")
        mode = modes[(modes.index(self.mode.get()) + 1) % len(modes)]
        self.mode.set(mode)
        self.line.set(
            {
                "Guide": "Ask for a local guide tip.",
                "Demonstration": "Autonomous demonstration unavailable.",
                "Coaching": "Step and replay coaching unavailable.",
            }[mode]
        )

    def move_overlay(self):
        positions = ("HUD right", "HUD left", "Hidden")
        value = positions[(positions.index(self.overlay_position.get()) + 1) % len(positions)]
        self.overlay_position.set(value)
        self.line.set("Controller overlay: " + value)

    def project_status(self):
        observed = self.observed
        if not self.gov or not observed or not observed.available:
            self.driver.set("Driver unconfirmed")
            self.output.set("Output disconnected")
        elif self.gov.policy.halted:
            self.driver.set("Driver unconfirmed · companion halted")
            self.output.set("Output neutral" if observed.frame == GamepadFrame.neutral() else "Output unconfirmed")
        elif not self.step_until or not self.fresh_step():
            self.driver.set("Driver unconfirmed")
            self.output.set("Awaiting fresh output")
        else:
            self.driver.set("Companion step authorized")
            self.output.set("Right submitted" if "DPAD_RIGHT" in observed.frame.buttons else "Neutral submitted")
            return
        if observed and observed.applied_at is not None:
            self.invalid_through = max(self.invalid_through, observed.applied_at)

    def fresh_step(self):
        now = time.monotonic()
        return (
            self.observed.applied_at is not None
            and self.observed.applied_at > self.invalid_through
            and 0 <= now - self.observed.applied_at <= step.TTL_MS / 1000
            and now < self.step_until
            and self.gov.focus()
        )

    def stop(self, reason, preserve_owner=False):
        self.pending_step = None
        self.step_until = 0.0
        self.gestures.reset()
        self.hold_hint.set("")
        if not preserve_owner:
            self.companion_requested = False
        try:
            if self.gov:
                self.gov.handle("halt", {"reason": reason})
        finally:
            self.project_status()
            self.draw_controller()
        self.line.set(f"{reason}. Demo paused.")
        self.log.append("workbench_halt", reason=reason)

    def hand_back(self):
        if (
            not self.native
            or not self.observed
            or not self.observed.available
            or self.library is not None
            or target(self.game) != self.native.hwnd
            or not user.IsWindowVisible(self.native.hwnd)
        ):
            self.line.set("Open a game with controller output available before handing back.")
            return
        self.stop("Hand-back request")
        self.companion_requested = True
        self.line.set("Hand-back requested. Awaiting an authorized routine.")
        self.log.append("hand_back_requested")

    def pause_for_composer(self):
        self.stop("Companion input paused", preserve_owner=True)

    def poll_physical(self):
        p = self.physical
        if not p:
            return
        try:
            if p.refresh():
                self.gestures.reset()
                new_layout = resolve_layout(attached_gamepads(), self.layout_override)
                if new_layout != self.layout:
                    self.layout = new_layout
                    if self.overlay:
                        self.overlay.layout = new_layout
                        self.overlay.last = None
                        self.draw_controller()
            host = user.GetAncestor(self.root.winfo_id(), 2)
            active = user.GetForegroundWindow() == host
            if not active:
                self.gestures.reset()
                p.samples.clear()
            now = time.monotonic()
            while p.samples:
                at, touch, guide = p.samples.popleft()
                if now - at > MAX_GAP:
                    self.gestures.reset()
                    continue
                player_driving = not (self.companion_requested or self.step_until)
                for event in self.gestures.sample(at, touch, guide, player_driving, active):
                    self.log.append("physical_gesture", action=event)
                    if event == "take_control":
                        self.stop("DualSense takeover")
                    elif event == "hand_back":
                        self.hand_back()
                    elif event == "ask":
                        self.pause_for_composer()
                        self.entry.focus_set()
                        self.line.set("Ask Powder Ranger Bot. Enter sends.")
            progress = self.gestures.progress(now)
            if not progress:
                self.hold_hint.set("")
            else:
                action, fraction = progress
                name, total = {"take_control": ("Take control", 3), "hand_back": ("Hand back", 5), "ask": ("Ask", 3)}[
                    action
                ]
                self.hold_hint.set(f"{name}: {max(1, math.ceil(total * (1 - fraction)))}s")
        finally:
            self.root.after(20, self.poll_physical)

    def submit(self, _):
        question = self.entry.get().strip()
        if question:
            self.entry.delete(0, "end")
            self.answer(question)
        return "break"

    def answer(self, question):
        if self.game and self.game.observe_only and question.casefold() in ("tip", "status", "what now?"):
            from aether_mgs_stock_observer import TIPS

            if self.stock_last and self.stock_confirmed and time.monotonic() - self.stock_last[0] <= 2:
                self.line.set(TIPS[self.stock_confirmed])
            elif self.stock_history:
                observed_at, label = self.stock_history
                age = int(max(0, time.monotonic() - observed_at))
                self.line.set(f"Last observed {age}s ago (not live): {TIPS[label]}")
            else:
                self.line.set("No fresh game observation. Focus the standalone GOG game. Player has control.")
            return
        self.line.set(companion_knowledge.answer(question, self.game, self.topics(self.game)))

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
            self.line.set(f"Waiting for game focus · {max(0, deadline - time.monotonic()):.1f} s remaining")
            self.native.request_focus()
            self.root.after(round(step.FOCUS_RETRY_S * 1000), self.await_focus, hwnd, token, deadline)
            return
        self.pending_step = None
        now = time.monotonic()
        messages = step.step_messages(now)
        self.gov.handle(*messages[0])
        try:
            allowed = self.gov.stats["allowed"]
            for message in messages[1:]:
                self.gov.handle(*message)
            if self.gov.stats["allowed"] != allowed + 1:
                self.stop("Governor declined step")
                return
            self.line.set("Supervised step accepted")
            self.step_until = now + step.STEP_WINDOW_S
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
            self.project_status()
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

    def open_library(self):
        if self.library is not None:
            return
        self.stop("Game Library")
        self.aperture.place_forget()
        if self.overlay:
            self.overlay.hide()
        panel = self.library = tk.Frame(self.viewport, bg=INK)
        panel.place(relwidth=1, relheight=1)
        self.library_button.configure(text="Back to Game")
        self.label(panel, "GAME LIBRARY", LIGHT).pack(anchor="w", padx=16, pady=(7, 2))
        tk.Label(
            panel, text="Installed on this PC  •  Tab to browse, Enter to launch", bg=INK, fg=LIGHT, anchor="w"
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
        for shelf in dict.fromkeys(card.platform for card in cards):
            self.label(shelves, shelf, MINT).pack(anchor="w", padx=5, pady=(9, 4))
            for card in (item for item in cards if item.platform == shelf):
                row = tk.Frame(shelves, bg=PANEL, padx=12, pady=9)
                row.pack(fill="x", pady=(0, 6))
                info = tk.Frame(row, bg=PANEL)
                info.pack(side="left", fill="x", expand=True)
                self.label(info, card.title, LIGHT).pack(anchor="w")
                text = card.description if card.installed else (card.problem or "Not installed or path unavailable")
                tk.Label(info, text=text, bg=PANEL, fg=LIGHT, anchor="w").pack(fill="x")
                ready = card.installed and bool(card.executable or card.launch_uri)
                verb = "Play" if card.executable else "Open in launcher"
                action = tk.Button(
                    row,
                    text=verb if ready else "Unavailable",
                    command=lambda selected=card: self.launch_game(selected),
                    state="normal" if ready else "disabled",
                    bg=INK,
                    fg="white",
                    highlightthickness=2,
                    highlightcolor=MINT,
                    padx=14,
                    pady=3,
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
        if plan.action == launch_plan.HANDOFF:
            try:
                os.startfile(card.launch_uri)
                self.line.set(plan.message)
                self.log.append("launcher_handoff", game=card.id, launcher=card.platform)
            except OSError as err:
                self.line.set(f"Could not open {card.platform}: {err}")
            return
        if plan.action == launch_plan.REFUSE_SWITCH:
            self.line.set(plan.message)
            return
        if self.game != card:
            self.game_process = None
        self.game = card
        self.close_library()
        if plan.action == launch_plan.FOCUS_ATTACHED:
            self.native.request_focus()
        if plan.action != launch_plan.START:
            self.line.set(
                "Standalone game selected. Focus it to observe; player has control."
                if card.observe_only and plan.action == launch_plan.ATTACH_EXISTING
                else plan.message
            )
            return
        try:
            self.launch_seen = False
            self.game_process = subprocess.Popen([str(card.executable)], cwd=card.executable.parent)
            self.log.append("game_launch", game=card.id, path=str(card.executable), pid=self.game_process.pid)
            self.line.set(plan.message)
        except OSError as err:
            self.line.set(f"Game launch failed: {err}")

    def refresh_stock(self, hwnd):
        from aether_mgs_stock_observer import TIPS, observe

        if self.stock_future is not None and self.stock_future.done():
            try:
                sample = self.stock_future.result()
                if sample and time.monotonic() - sample[0] <= 1.5:
                    self.stock_last = sample
                    label = sample[2]
                    if self.stock_pending_label == label and self.stock_confirmed != label:
                        self.stock_confirmed = label
                        self.log.append("stock_scene_candidate", pid=sample[1], label=label, control="player")
                    if self.stock_confirmed == label:
                        self.stock_history = (sample[0], label)
                    self.stock_pending_label = label
                else:
                    self.stock_pending_label = None
                    if self.stock_confirmed is not None:
                        self.log.append(
                            "stock_observation_paused", reason="No fresh foreground frame", control="player"
                        )
                    self.stock_confirmed = None
            except (OSError, RuntimeError, ValueError) as err:
                self.stock_confirmed = None
                self.log.append("stock_capture_error", error=str(err))
            self.stock_future = None
        if hwnd and self.stock_future is None:
            self.stock_future = self.stock_pool.submit(observe, self.game.executable)
        if hwnd and self.stock_last and self.stock_confirmed and time.monotonic() - self.stock_last[0] <= 2:
            self.signal.set("Standalone GOG | Observation only\n" + TIPS[self.stock_confirmed])
        elif hwnd:
            if self.stock_history:
                observed_at, label = self.stock_history
                age = int(max(0, time.monotonic() - observed_at))
                self.signal.set(f"Observation paused | Last observed {age}s ago (not live)\n{TIPS[label]}")
            else:
                self.signal.set("Standalone GOG | Player control\nFocus the game for fresh observations.")
        else:
            self.signal.set("Waiting for the standalone GOG game.")
        if self.overlay:
            self.overlay.hide()
        self.root.after(350, self.refresh)

    def refresh(self):
        self.project_status()
        if self.library is not None:
            self.root.after(200, self.refresh)
            return
        hwnd = target(self.game)
        if self.game_process and not self.launch_seen:
            if hwnd:
                self.launch_seen = True
            elif self.game_process.poll() is not None:
                self.line.set(f"The game closed before opening a window (exit {self.game_process.returncode}).")
                self.game_process = None
        if self.game and self.game.observe_only:
            self.refresh_stock(hwnd)
            return
        overlay_positioned = False
        if self.native and self.native.hwnd != hwnd:
            self.stop("Game window disconnected")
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
                            self.native = NativeView(hwnd, self.aperture.winfo_id())
                            self.log.append("native_window_embedded", hwnd=hwnd, parent=self.native.host)
                            self.line.set(f"{self.game.title} is attached.")
                        visible = bool(user.IsWindowVisible(hwnd))
                        self.signal.set("" if visible else "Game window is hidden. No bot input.")
                        if (
                            visible
                            and self.overlay
                            and self.overlay_position.get() != "Hidden"
                            and user.GetForegroundWindow() == host
                        ):
                            x, y, _, _ = bounds(hwnd)
                            self.overlay.show(
                                x
                                + (
                                    width - self.overlay.WIDTH - 12
                                    if self.overlay_position.get() == "HUD right"
                                    else 12
                                ),
                                y + min(211, max(0, height - self.overlay.HEIGHT)),
                            )
                            self.draw_controller()
                            overlay_positioned = True
        except (OSError, tk.TclError) as err:
            self.aperture.place_forget()
            self.signal.set(f"Game could not embed: {err}")
        if self.overlay and not overlay_positioned:
            self.overlay.hide()
        # Only geometry is polled. The existing game renders independently of Tk.
        self.root.after(200, self.refresh)

    def draw_controller(self):
        if not self.overlay:
            return
        active = (
            self.gov and self.observed and self.observed.available and not self.gov.policy.halted and self.fresh_step()
        )
        frame = self.observed.frame if active else GamepadFrame.neutral()
        label = "" if active else "No bot output"
        self.overlay.render(frame, label)

    def close(self):
        self.stop("Console closed")
        self.stock_pool.shutdown(wait=False, cancel_futures=True)
        try:
            if self.physical:
                self.physical.close()
        finally:
            self.detach_and_destroy()

    def detach_and_destroy(self):
        try:
            if self.native and target(self.game) == self.native.hwnd:
                self.native.detach()
        finally:
            try:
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
    stock = next((card for card in local_catalog() if card.observe_only and card.installed), None)
    if stock and ("--observe-stock" in sys.argv or target(stock)):
        app.after(250, lambda: console.launch_game(stock))
    app.mainloop()
