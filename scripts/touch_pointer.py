"""Touchpad-to-cursor mapping for the DualSense. Pure numbers: no Windows calls, no Governor.

The pad's touch surface is 1920 x 1080. Finger motion becomes a cursor delta. A short press is a
click. The top-right corner hold stays the AI handover and is not a click.
"""

TOUCH_MAX_X, TOUCH_MAX_Y = 1919, 1079
CORNER_X, CORNER_Y = 1280, 540
SCALE = 1.2
JUMP = 400  # a new finger, not a swipe
TAP_S = 0.8


def finger(report_point):
    """Clamp a decoded (x, y) onto the pad, or None."""
    if not report_point:
        return None
    x, y = report_point
    return max(0, min(TOUCH_MAX_X, int(x))), max(0, min(TOUCH_MAX_Y, int(y)))


def cursor_delta(last, point, scale=SCALE):
    """Pixels to move the Windows cursor, or None when this sample must not move it."""
    if not last or not point:
        return None
    dx, dy = point[0] - last[0], point[1] - last[1]
    if abs(dx) > JUMP or abs(dy) > JUMP:
        return None
    if not (dx or dy):
        return 0, 0
    return round(dx * scale), round(dy * scale)


def tap_is_click(pressed_at, released_at, limit=TAP_S):
    return pressed_at is not None and released_at - pressed_at < limit


def in_handover_corner(pressed, point):
    """The existing AI handover: touchpad click held in the top-right corner."""
    point = finger(point)
    return bool(pressed and point and point[0] >= CORNER_X and point[1] <= CORNER_Y)
