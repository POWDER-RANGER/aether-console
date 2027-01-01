"""The PR-REX badge is an original SVG the owner can edit, and the canvas can be built. SYNTHETIC."""

from pathlib import Path

SVG = Path(__file__).resolve().parents[1] / "scripts" / "prrex-avatar.svg"


def test_the_avatar_svg_is_original_and_marked_prrex():
    text = SVG.read_text(encoding="utf-8")
    assert "PR-REX" in text
    assert "Not a copy of any commercial mech" in text
    assert "<svg" in text
