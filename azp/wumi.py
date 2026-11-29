"""Offline receipt for one supervised Wumi visit. Never accesses the game."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re

from PIL import Image


def parse_count(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"([0-9]{1,4})/([0-9]{1,4})", value)
    if not match:
        raise ValueError("counter must be found/total")
    found, total = map(int, match.groups())
    if not 0 < total or found > total:
        raise ValueError("counter must satisfy 0 <= found <= total and total > 0")
    return found, total


def _frame_digest(path: str) -> str:
    data = Path(path).read_bytes()
    with Image.open(BytesIO(data)) as img:
        if img.format != "PNG":
            raise ValueError("not a PNG")
        # Compare observed pixels, not metadata, file names or compression.
        img.load()
        rgba = img.convert("RGBA")
        return sha256(f"{rgba.width}x{rgba.height}:".encode() + rgba.tobytes()).hexdigest()


def receipt(*, site: str, observation: str, before_region: str | None = None,
            after_region: str | None = None, before_count: str | None = None,
            after_count: str | None = None, before_frame: str | None = None,
            after_frame: str | None = None) -> dict:
    """Reconcile operator-reviewed screenshots; never infers semantics from pixels."""
    result = {"site": site, "observation": observation, "status": "unverified",
              "verified_new": 0, "before_region": before_region, "after_region": after_region,
              "before_count": before_count, "after_count": after_count}

    def finish(reason: str, status: str = "unverified") -> dict:
        return dict(result, reason=reason, status=status, verified_new=int(status == "found"))

    if not all((before_region, after_region, before_count, after_count, before_frame, after_frame)):
        return finish("missing_reviewed_evidence")
    if before_region.strip() != after_region.strip():
        return finish("region_mismatch")
    try:
        bf, bt = parse_count(before_count)
        af, at = parse_count(after_count)
    except ValueError:
        return finish("invalid_count")
    try:
        first = _frame_digest(before_frame)
        last = _frame_digest(after_frame)
    except (OSError, ValueError, Image.DecompressionBombError):
        return finish("unreadable_frame")
    if first == last:
        return finish("duplicate_frame")
    if bt != at:
        return finish("regional_total_changed")
    if observation == "discovery" and af == bf + 1:
        return finish("reviewed_discovery_and_counter_increment", "found")
    if observation == "empty-site" and af == bf:
        return finish("reviewed_exact_site_empty_and_counter_unchanged", "empty_site")
    if observation == "unverified":
        return finish("no_reviewed_site_outcome")
    return finish("counter_does_not_match_observation")
