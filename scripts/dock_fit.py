"""Fit a game picture into the console viewport without changing its aspect ratio."""


def fit_in(room_w, room_h, source_w, source_h):
    """Largest size that fits in the room and keeps the source aspect. Letterbox is the leftover room."""
    room_w, room_h = max(1, int(room_w)), max(1, int(room_h))
    source_w, source_h = max(1, int(source_w)), max(1, int(source_h))
    ratio = source_w / source_h
    if room_w / room_h > ratio:
        height = room_h
        width = round(height * ratio)
    else:
        width = room_w
        height = round(width / ratio)
    return max(1, min(width, room_w)), max(1, min(height, room_h))
