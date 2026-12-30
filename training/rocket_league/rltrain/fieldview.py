"""The field from above: ball, cars, boost, score. Drawn as a picture, shown in a window."""

from __future__ import annotations

import math
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from rlgym.rocket_league.common_values import BOOST_LOCATIONS

from .arena import BACK, CORNER, NET, POST, SIDE

WIDTH, HEIGHT = 1000, 720
TOP_BAR = 56
MARGIN = 14
SCALE = min((WIDTH - 2 * MARGIN) / (2 * NET), (HEIGHT - TOP_BAR - 2 * MARGIN) / (2 * SIDE))
MIDDLE = (WIDTH / 2, TOP_BAR + (HEIGHT - TOP_BAR) / 2)

GROUND, LINE, TEXT, DIM = "#10151c", "#3b4a5c", "#e8eef5", "#8fa1b5"
BLUE, ORANGE, BALL, PAD = "#4da3ff", "#ff9a3d", "#f4f6f8", "#e8c547"


def point(x: float, y: float) -> tuple[float, float]:
    """Game position to picture position, seen from above: blue's goal on the left, a right turn turns right."""
    return MIDDLE[0] + y * SCALE, MIDDLE[1] - x * SCALE


def _font(size: int):
    return ImageFont.load_default(size)


def _background() -> Image.Image:
    picture = Image.new("RGB", (WIDTH, HEIGHT), GROUND)
    draw = ImageDraw.Draw(picture)
    s, b, c, p, n = SIDE, BACK, CORNER, POST, NET
    outline = [(s, -b + c), (s, b - c), (s - c, b), (p, b), (p, n), (-p, n), (-p, b), (-s + c, b), (-s, b - c)]
    outline += [(-s, -b + c), (-s + c, -b), (-p, -b), (-p, -n), (p, -n), (p, -b), (s - c, -b), (s, -b + c)]
    draw.line([point(*q) for q in outline], fill=LINE, width=3, joint="curve")
    draw.line([point(-s, 0), point(s, 0)], fill=LINE, width=1)
    x, y = point(0, 0)
    ring = 900 * SCALE
    draw.ellipse([x - ring, y - ring, x + ring, y + ring], outline=LINE)
    draw.line([point(-p, -b), point(p, -b)], fill=BLUE, width=3)
    draw.line([point(-p, b), point(p, b)], fill=ORANGE, width=3)
    return picture


_empty: Image.Image | None = None


def draw(state, *, score=(0, 0), title="", note="") -> Image.Image:
    global _empty
    _empty = _empty or _background()
    picture = _empty.copy()
    pen = ImageDraw.Draw(picture)
    for (px, py, pz), timer in zip(BOOST_LOCATIONS, state.boost_pad_timers):
        x, y = point(px, py)
        r = 6 if pz > 72 else 2.5
        pen.ellipse([x - r, y - r, x + r, y + r], fill=PAD if timer <= 0 else None, outline=PAD)
    for car in state.cars.values():
        colour = ORANGE if car.team_num else BLUE
        x, y = point(*car.physics.position[:2])
        ahead = math.atan2(-car.physics.forward[0], car.physics.forward[1])
        lift = 1 + car.physics.position[2] / 2000
        shape = [(13, 0), (-9, 8), (-5, 0), (-9, -8)]
        cos, sin = math.cos(ahead) * lift, math.sin(ahead) * lift
        pen.polygon([(x + a * cos - b * sin, y + a * sin + b * cos) for a, b in shape], fill=colour)
        pen.rectangle([x - 15, y + 17, x + 15, y + 21], outline=DIM)
        pen.rectangle([x - 15, y + 17, x - 15 + 30 * car.boost_amount / 100, y + 21], fill=PAD)
    x, y = point(*state.ball.position[:2])
    # Higher ball, bigger ball.
    r = 92 * SCALE * (1 + state.ball.position[2] / 800)
    pen.ellipse([x - r, y - r, x + r, y + r], fill=BALL)
    pen.text((MARGIN, 14), title, font=_font(18), fill=TEXT)
    middle = WIDTH / 2
    pen.text((middle - 14, 10), str(score[0]), font=_font(28), fill=BLUE, anchor="ra")
    pen.text((middle, 10), "-", font=_font(28), fill=DIM, anchor="ma")
    pen.text((middle + 14, 10), str(score[1]), font=_font(28), fill=ORANGE)
    pen.text((WIDTH - MARGIN, 14), note, font=_font(18), fill=DIM, anchor="ra")
    return picture


class Watcher:
    """Plays matches and hands out pictures; swaps in the newest checkpoint between looks."""

    def __init__(self, load, stage, *, arena: str, ticks: int, best: bool, seed: int | None = None):
        from .play import moments

        self.load = load
        self.policy, self.label = load(None)
        self.stream = moments(self.policy, stage, arena=arena, ticks=ticks, seed=seed, best=best)
        self.send = None
        self.score, self.touches, self.stage = [0, 0], 0, stage
        self.checked = time.monotonic()

    def next(self) -> Image.Image:
        if time.monotonic() - self.checked > 5:
            self.checked = time.monotonic()
            found = self.load(self.label)
            if found:
                self.send, self.label = found
        state, _ = self.stream.send(self.send) if self.send else next(self.stream)
        self.send = None
        self.touches += sum(car.ball_touches > 0 for car in state.cars.values())
        if state.goal_scored:
            self.score[state.scoring_team] += 1
        return draw(state, score=self.score, title=self.label, note=f"{self.stage.name} · touches {self.touches}")


def show(watcher: Watcher, ticks: int) -> None:
    import tkinter

    from PIL import ImageTk

    window = tkinter.Tk()
    window.title("Bot training: field view")
    window.configure(bg=GROUND)
    panel = tkinter.Label(window, bd=0)
    panel.pack()
    window.bind("<Escape>", lambda _event: window.destroy())
    pause = ticks / 120

    def tick():
        began = time.monotonic()
        photo = ImageTk.PhotoImage(watcher.next())
        panel.configure(image=photo)
        panel.image = photo
        window.after(max(1, int((pause - (time.monotonic() - began)) * 1000)), tick)

    tick()
    window.mainloop()


def save_clip(watcher: Watcher, ticks: int, seconds: float, path: Path) -> None:
    frames = [watcher.next() for _ in range(max(1, int(seconds * 120 / ticks)))]
    if path.suffix.lower() == ".png":
        frames[-1].save(path)
        return
    small = [f.resize((WIDTH // 2, HEIGHT // 2)).quantize(48) for f in frames]
    small[0].save(path, save_all=True, append_images=small[1:], duration=int(ticks / 120 * 1000), loop=0)
