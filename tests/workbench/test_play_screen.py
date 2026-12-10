"""SYNTHETIC Windows workbench tests. All game and output devices are isolated."""

import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="native Windows workbench")


@pytest.fixture
def console(tmp_path, monkeypatch):
    import tkinter as tk

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    import ranger_console as ui

    monkeypatch.setattr(ui, "BASE", tmp_path)
    monkeypatch.setattr(ui, "attached_gamepads", lambda: ())
    monkeypatch.setattr(ui, "PhysicalPad", Mock(side_effect=OSError("fixture")))
    monkeypatch.setattr(ui, "ControllerOverlay", Mock())
    monkeypatch.setattr(ui, "local_catalog", lambda: ())
    monkeypatch.setattr(ui, "target", lambda game: 0)
    monkeypatch.setattr(
        ui,
        "VGamepadAdapter",
        lambda **kwargs: SimpleNamespace(name="fixture", apply=lambda frame: None, close=lambda: None),
    )
    root = tk.Tk()
    app = ui.Console(root)
    root.update_idletasks()
    yield app, ui
    app.native = None
    app.close()


def test_library_modes_stop_and_enter(console):
    app, _ = console
    assert app.library is not None and app.stop_button.winfo_ismapped()
    app.close_library()
    app.root.geometry("680x500")
    app.root.update_idletasks()
    assert app.stop_button.winfo_rootx() + app.stop_button.winfo_width() <= app.root.winfo_rootx() + 680
    assert app.viewport.winfo_height() > 0.65 * app.root.winfo_height()
    app.next_mode()
    assert app.mode.get() == "Demonstration" and app.gov.policy.halted
    app.next_mode()
    assert app.mode.get() == "Coaching" and app.gov.stats["allowed"] == 0
    assert app.entry.bind("<KP_Enter>") and app.entry.bind("<Return>")
    app.move_overlay()
    assert app.overlay_position.get() == "HUD left"
    app.move_overlay()
    assert app.overlay_position.get() == "Hidden"
    app.stop_button.invoke()
    assert app.gov.kill.tripped


def test_project_only_fresh_accepted_step(console, monkeypatch):
    app, ui = console
    app.close_library()
    app.native = SimpleNamespace(hwnd=12, has_focus=lambda: True)
    monkeypatch.setattr(ui, "target", lambda game: 12)
    app.pending_step = token = object()
    app.await_focus(12, token, time.monotonic() + 1)
    assert app.driver.get() == "Companion step authorized"
    app.gov.focus = lambda: False
    app.project_status()
    app.gov.focus = lambda: True
    app.project_status()
    assert app.driver.get() == "Driver unconfirmed"
    app.observed.applied_at -= 1
    app.project_status()
    assert app.driver.get() == "Driver unconfirmed"
    app.draw_controller()
    assert app.overlay.render.call_args.args[0] == ui.GamepadFrame.neutral()
    app.observed.available = False
    app.project_status()
    assert app.output.get() == "Output disconnected"
    app.hand_back()
    assert not app.companion_requested


def test_rejected_step_cannot_display_authority(console, monkeypatch):
    app, ui = console
    app.close_library()
    app.native = SimpleNamespace(hwnd=12, has_focus=lambda: True)
    monkeypatch.setattr(ui, "target", lambda game: 12)
    messages = ui.step.step_messages(time.monotonic())
    messages[-1][1]["created_at"] -= 10
    monkeypatch.setattr(ui.step, "step_messages", lambda now: messages)
    app.pending_step = token = object()
    app.await_focus(12, token, time.monotonic() + 1)
    assert app.gov.stats["denied"] == 1 and app.gov.policy.halted
    assert app.step_until == 0 and "declined" in app.line.get()
