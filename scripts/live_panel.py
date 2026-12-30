"""The live-data strip in the console's panel: a small pitch seen from above, and score, clock, boost and ball speed."""

import math
import tkinter as tk

from live_state import score_line

WIDTH, HEIGHT = 150, 104
HALF_LENGTH, HALF_WIDTH = 6000, 4200  # goal to goal including the goals, and wall to wall, in game units
COLORS = {"blue": "#5aa9ff", "orange": "#ff9d42"}
BALL, YOU, LINE = "#ffffff", "#f2c230", "#4a2a30"


def spot(xyz):
    """Blue's goal is on the left. The game's axes are left-handed, so its +x points up here."""
    across = min(max(xyz[1] / HALF_LENGTH, -1), 1)
    up = min(max(xyz[0] / HALF_WIDTH, -1), 1)
    return WIDTH / 2 + across * (WIDTH / 2 - 6), HEIGHT / 2 - up * (HEIGHT / 2 - 6)


class LivePanel:
    def __init__(self, dock, bar, panel, background, foreground):
        self.panel = panel  # the chat, which gives up its right edge while there is data
        self.text = tk.StringVar(value="")
        self.label = tk.Label(
            bar, textvariable=self.text, bg=bar["bg"], fg=foreground, padx=10, font=("Segoe UI", 9, "bold")
        )
        self.canvas = tk.Canvas(dock, width=WIDTH, height=HEIGHT, bg=background, highlightthickness=0)
        self.shown = False

    def show(self, state):
        if state is None:
            self.hide()
            return
        if not self.shown:
            self.label.pack(side="left", pady=2)
            self.canvas.pack(side="right", padx=8, before=self.panel)
            self.shown = True
        self.text.set(score_line(state))
        self.draw(state)

    def hide(self):
        if self.shown:
            self.label.pack_forget()
            self.canvas.pack_forget()
            self.shown = False

    def draw(self, state):
        c = self.canvas
        c.delete("all")
        c.create_rectangle(3, 3, WIDTH - 3, HEIGHT - 3, outline=LINE)
        c.create_line(WIDTH / 2, 3, WIDTH / 2, HEIGHT - 3, fill=LINE)
        for car in state.cars:
            if car.demolished:
                continue
            x, y = spot(car.xyz)
            nose = x + 8 * math.sin(car.yaw), y - 8 * math.cos(car.yaw)
            c.create_line(x, y, *nose, fill=COLORS.get(car.team, LINE), width=2)
            c.create_oval(
                x - 4, y - 4, x + 4, y + 4, fill=COLORS.get(car.team, LINE), outline=YOU if car.you else "", width=2
            )
        if state.ball_xyz:
            x, y = spot(state.ball_xyz)
            c.create_oval(x - 3, y - 3, x + 3, y + 3, fill=BALL, outline="")
