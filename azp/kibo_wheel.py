"""Visual calibration for the customized CloudShell Kibo quick wheel."""
from __future__ import annotations

import numpy as np
from PIL import Image

# Captured at 1280x720. Each element has a badge center, its approximate
# palette color and the center of its clickable card. Do not use badge
# coordinates as click targets: one card can display multiple attributes.
SIZE = (1280, 720)
_BADGES = {
    "fire": ((639, 257), (236, 127, 127), (639, 240)),
    "earth": ((739, 310), (205, 155, 119), (739, 292)),
    "grass": ((434, 364), (164, 213, 96), (434, 346)),
    "ice": ((640, 364), (137, 211, 211), (640, 346)),
    "water": ((845, 364), (132, 193, 243), (845, 347)),
    "light": ((739, 419), (220, 204, 112), (739, 399)),
    "thunder": ((650, 473), (140, 157, 241), (640, 443)),
}
_DARK_BADGE = ((628, 473), (153, 128, 198))
# Wind is on the top-left card, paired with a light badge in this profile.
_WIND_BADGE = ((527, 310), (236, 159, 91))
_WIND_LIGHT_BADGE = ((550, 310), (220, 204, 112))
_WIND_CARD = (538, 292)


def _badge_present(pixels: np.ndarray, xy: tuple[int, int], color: tuple[int, int, int]) -> bool:
    x, y = xy
    crop = pixels[y - 5:y + 6, x - 5:x + 6]
    # Limit color tolerance so water and thunder can't substitute for each other.
    distance = np.abs(crop - color)
    matches = (distance.max(axis=2) <= 27) & (distance.sum(axis=2) <= 52)
    return np.count_nonzero(matches) >= 24


def inspect_wheel(frame: Image.Image) -> dict:
    """Return visually confirmed 1920x1080 card locations, never blind defaults."""
    if frame.width < 640 or abs(frame.width / frame.height - 16 / 9) > 0.025:
        return {"ok": False, "reason": "unsupported_aspect", "elements": {}}
    normalized = frame.convert("RGB")
    if normalized.size != SIZE:
        normalized = normalized.resize(SIZE, Image.Resampling.BILINEAR)
    pixels = np.asarray(normalized, dtype=np.int16)
    # Require the light wheel instruction strip on both sides of its text.
    for x in (460, 820):
        strip = pixels[155:166, x - 5:x + 6]
        neutral = (strip.min(axis=2) > 150) & (np.ptp(strip, axis=2) < 39)
        if neutral.mean() < 0.60:
            return {"ok": False, "reason": "wheel_banner_not_detected", "elements": {}}
    found = {}
    for name, (xy, color, card) in _BADGES.items():
        if not _badge_present(pixels, xy, color):
            continue
        if name == "thunder" and not _badge_present(pixels, *_DARK_BADGE):
            continue
        found[name] = tuple(round(v * 1.5) for v in card)
    # Check the overall arrangement in addition to the requested badge.
    if len(found) < 5:
        return {"ok": False, "reason": "unrecognized_wheel_layout", "elements": {}}
    if "thunder" in found:
        # One card with a verified dark and thunder pair. This is not a separate slot.
        found["dark"] = found["thunder"]
    if _badge_present(pixels, *_WIND_BADGE) and _badge_present(pixels, *_WIND_LIGHT_BADGE):
        found["wind"] = tuple(round(v * 1.5) for v in _WIND_CARD)
    return {"ok": True, "profile": "custom_cloud", "elements": found}
