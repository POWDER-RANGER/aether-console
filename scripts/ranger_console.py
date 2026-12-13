"""Local Windows companion for an externally launched, windowed game."""

import ctypes as ct
import math
import os
import subprocess
import sys
import time
import tkinter as tk
from ctypes import wintypes as wt
from pathlib import Path

import companion_knowledge
import launch_plan
import psutil
import supervised_step as step
from controller_overlay import ControllerOverlay, ObservedOutput
from controller_profiles import attached_gamepads, resolve_layout
from game_catalog import local_catalog, same_executable
from native_view import DockedView, NativeView, bounds, client_size, user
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

LIVE = Path(__file__).resolve().parent.parent / "agent-eval" / "live"
sys.path.insert(0, str(LIVE))  # botlink and directives are pure standard-library modules
import botlink  # noqa: E402
import directives  # noqa: E402

BASE = Path(os.environ["LOCALAPPDATA"]) / "AetherGameCompanion"
DOCK = "--dock" in sys.argv  # dock the game over the viewport instead of reparenting it (see DockedView)
BOT_MODE = "--bot" in sys.argv  # the context box and Hand Back drive the live agent (agent-eval/live/agent_runner.py)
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
    width, height = min(950, max(360, work_w - 32)), min(775, max(300, work_h - 50))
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
        self.pending_step = None
        self.step_until = 0.0
        self.gov = None
        self.native = None
        self.overlay = None
        self.observed = None
        self.physical = None
        self.gestures = PadGestures()
        self.knowledge = {}
        self.reference_facts = {}
        self.companion_requested = False
        self.runner = None  # the live agent process, when Hand Back started one
        self.runner_log = None
        # Determine the player-facing model before creating our own virtual pad.
        self.layout_override = next(
            (arg.partition("=")[2] for arg in sys.argv if arg.startswith("--controller-layout=")), None
        )
        self.layout = resolve_layout(attached_gamepads(), self.layout_override)
        self.run = BASE / "runs" / str(time.time_ns())
        self.run.mkdir(parents=True)
        self.log = IntentLog(self.run / "events.jsonl")
        self.link = botlink.BotLink(self.run / "bot")
        root.title("Æther | Ranger Console")
        root.configure(bg=INK)
        fit_work_area(root)
        self.line = tk.StringVar(value="Physical controller owns play.")
        self.signal = tk.StringVar(value="Looking for game window")
        self.driver = tk.StringVar(value="Player driving")
        self.output = tk.StringVar(value="Output disconnected")
        self.hold_hint = tk.StringVar(value="")
        self.label(root, "ÆTHER   /   RANGER CONSOLE", MINT).pack(anchor="w", padx=14, pady=(9, 2))
        self.viewport = tk.Label(root, bg="#030606", fg=MINT, textvariable=self.signal, compound="center")
        self.viewport.pack(fill="both", expand=True, padx=4, pady=2)
        self.aperture = tk.Frame(self.viewport, bg="#010203", borderwidth=0, highlightthickness=0)
        bar = tk.Frame(root, bg=PANEL)
        bar.pack(fill="x")
        self.label(bar, "Powder Ranger Bot   •   Companion Active", MINT).pack(side="left", padx=8)
        for value in (self.driver, self.output, self.hold_hint):
            tk.Label(bar, textvariable=value, bg=PANEL, fg=LIGHT, padx=8).pack(side="left")
        controls = tk.Frame(root, bg=INK)
        controls.pack(fill="x", padx=5, pady=4)
        for name, action in [
            ("Game Library", self.toggle_library),
            ("Take Control", self.take_control),
            ("Hand Back", self.hand_back),
            ("Ask for Tip", lambda: self.answer("tip")),
            ("Pause Demo", None),
            ("Replay Last Move", None),
            ("STOP", lambda: self.stop("STOP")),
        ]:
            button = tk.Button(
                controls,
                text=name,
                command=action,
                state="normal" if action else "disabled",
                bg="#993b38" if name == "STOP" else PANEL,
                fg="white",
                relief="flat",
                highlightthickness=1,
                highlightcolor=MINT,
                padx=8,
            )
            bind_button_enter(button)
            if name == "Game Library":
                self.library_button = button
            button.pack(side="right" if name == "STOP" else "left", padx=2)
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
            self.output.set(step.output_unavailable(err))  # stays visible after the library's "Demo paused" line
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
        auto = next((a.partition("=")[2] for a in sys.argv if a.startswith("--game=")), None)
        if auto:
            self.root.after(600, self.autolaunch, auto)
        if BOT_MODE:
            self.root.after(300, self.poll_bot)

    @staticmethod
    def label(parent, text, color):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=("Segoe UI", 10, "bold"))

    def stop(self, reason, preserve_owner=False):
        self.pending_step = None
        self.step_until = 0.0
        self.gestures.reset()
        self.hold_hint.set("")
        if self.gov:
            self.gov.handle("halt", {"reason": reason})
            self.output.set("Virtual output • neutral")
        if not preserve_owner:
            self.companion_requested = False
        self.driver.set("Companion ready" if self.companion_requested else "Player driving")
        self.draw_controller()
        self.line.set(f"{reason}. Demo paused.")
        self.log.append("workbench_halt", reason=reason)

    def autolaunch(self, game_id):
        """--game=<id>: launch that catalog card straight into the viewport (no standalone window)."""
        try:
            card = next(c for c in local_catalog() if c.id == game_id)
        except (StopIteration, OSError, ValueError, KeyError, TypeError) as err:
            self.line.set(f"Could not find game {game_id!r} in the library: {err}")
            return
        self.launch_game(card)

    def dock_size(self):
        room_w, room_h = max(self.viewport.winfo_width() - 8, 160), max(self.viewport.winfo_height() - 8, 120)
        width = min(room_w, room_h * 4 // 3)
        return width, width * 3 // 4

    def take_control(self):
        self.link.set_owner(botlink.PLAYER)
        self.stop("Player takeover")
        if self.native:
            self.native.request_focus()
        if BOT_MODE and self.runner_alive():
            self.line.set("You have control. The bot is paused and sends nothing. Hand Back returns it.")

    def runner_alive(self):
        return bool(self.runner and self.runner.poll() is None)

    def start_runner(self):
        """Start the live agent against the embedded game. It pauses itself whenever the player owns control."""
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
                self.driver.set("Player driving")
                last = self.link.status().get("line", "")
                self.line.set(f"The bot run ended (exit {code}). {last} You have control.")
                self.log.append("bot_runner_ended", exit=code)
            elif self.runner_alive():
                status = self.link.status()
                owner = self.link.owner()
                self.driver.set("Bot driving" if owner == botlink.BOT else "Player driving (bot paused)")
                if status.get("line"):
                    self.line.set("Bot: " + status["line"])
        finally:
            self.root.after(300, self.poll_bot)

    def hand_back(self):
        if BOT_MODE:
            if not self.native:
                self.line.set("Open a game in the console before handing back.")
                return
            self.stop("Player handed back control", preserve_owner=True)
            self.companion_requested = True
            self.link.set_owner(botlink.BOT)
            self.native.request_focus()
            self.driver.set("Bot driving")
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
        self.driver.set("Companion ready")
        self.line.set("Control handed back. Output stays neutral until a play routine is ready.")
        self.log.append("controller_authority", owner="companion_ready")

    def pause_for_composer(self):
        if BOT_MODE and self.runner_alive():
            self.line.set("Typing: the bot waits, sends nothing, and resumes when you press Enter.")
            return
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
            if BOT_MODE and self.runner_alive():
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
        paths = getattr(card, "references", ()) if card else ()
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
            self.driver.set("Bot driving")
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
            self.output.set("Right" if "DPAD_RIGHT" in frame.buttons else "Neutral")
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
        self.signal.set("")  # the viewport label's text otherwise shows through over the library panel
        self.aperture.place_forget()
        if DOCK and self.native:
            self.native.hide()  # the docked game sits above the viewport: hide it while the library shows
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
            self.line.set(plan.message)
            return
        try:
            self.launch_seen = False
            self.game_process = subprocess.Popen([str(card.executable)], cwd=card.executable.parent)
            self.log.append("game_launch", game=card.id, path=str(card.executable), pid=self.game_process.pid)
            self.line.set(plan.message)
        except OSError as err:
            self.line.set(f"Game launch failed: {err}")

    def refresh(self):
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
                    if DOCK:  # the docked game is resized to the largest 4:3 picture the viewport holds
                        width, height = self.dock_size()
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
                            else:
                                self.native = NativeView(hwnd, self.aperture.winfo_id())
                                self.log.append("native_window_embedded", hwnd=hwnd, parent=self.native.host)
                            self.line.set(f"{self.game.title} is attached. Player has control.")
                        if DOCK and not user.IsIconic(host):
                            self.aperture.update_idletasks()
                            self.native.place(self.aperture.winfo_rootx(), self.aperture.winfo_rooty(), width, height)
                        visible = bool(user.IsWindowVisible(hwnd))
                        self.signal.set("" if visible else "Game window is hidden. No bot input.")
                        if visible and self.overlay and user.GetForegroundWindow() == host:
                            x, y, _, _ = bounds(hwnd)
                            self.overlay.show(
                                x + width - self.overlay.WIDTH - 12, y + min(211, max(0, height - self.overlay.HEIGHT))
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
        active = self.observed and self.observed.available
        frame = self.observed.frame if active else GamepadFrame.neutral()
        label = "" if active else "No bot output"
        self.overlay.render(frame, label)

    def close(self):
        self.stop("Console closed")
        self.link.set_owner(botlink.PLAYER)
        if self.runner_alive():
            self.runner.terminate()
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
    app.mainloop()
