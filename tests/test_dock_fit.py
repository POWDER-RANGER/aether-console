"""The docked game fills the viewport and keeps its aspect. SYNTHETIC sizes and pictures."""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ai_player  # noqa: E402
import dock_fit  # noqa: E402


def test_a_four_by_three_game_fills_the_viewport_and_letterboxes_the_rest():
    assert dock_fit.fit_in(1600, 900, 640, 480) == (1200, 900)
    assert dock_fit.fit_in(800, 900, 640, 480) == (800, 600)
    width, height = dock_fit.fit_in(1000, 1000, 640, 480)
    assert width == 1000 and height == 750
    assert width <= 1000 and height <= 1000


def test_the_radar_crop_stays_on_the_same_corner_after_the_picture_is_scaled():
    def scene(scale):
        image = Image.new("RGB", (640 * scale, 480 * scale))
        draw = ImageDraw.Draw(image)
        left, top, right, bottom = ai_player.RADAR_BOX
        draw.rectangle(
            (int(640 * scale * left), int(480 * scale * top), int(640 * scale * right), int(480 * scale * bottom)),
            fill=(0, 200, 0),
        )
        return image

    assert ai_player.radar(scene(1)) is not None
    assert ai_player.radar(scene(2)) is not None
    assert ai_player.radar(Image.new("RGB", (1280, 960))) is None
