"""3D flying-mount navigation and safe landing primitives."""
from __future__ import annotations

import math
import time
from typing import Dict

from . import input_ctl as ctl
from . import minimap, ocr_tpl
from . import vision
from .win import capture_client, focus_game


def detect_mount_state(img, hud) -> str:
    """Resolve ambiguous PC mount controls before sending a toggle or descent input."""
    if not hud["in_world_hud"]:
        return "unknown"
    if hud["is_flying"]:
        return "flying"
    if not ocr_tpl.is_ocr_available():
        return "unknown"
    hints = ocr_tpl.ocr_roi(img, roi=(1550, 510, 1890, 820), min_score=0.75)
    labels = ["".join(str(item["text"]).split()) for item in hints["items"]]
    if any("降低高度" in label or "下降高度" in label for label in labels):
        return "flying"
    if any("退出骑乘" in label for label in labels) and any("下降" in label for label in labels):
        return "flying"
    # The standalone mount action and its wheel appear together on foot.
    if any(label in ("骑乘", "骑乘T") for label in labels) and any("骑乘轮盘" in label for label in labels):
        return "on_foot"
    return "unknown"


def safe_land(max_sec: float = 6.5, dismount: bool = True, abort_fn=None) -> Dict[str, object]:
    """Pulse descent. A still viewport can also mean hovering, so never toggle T from it."""
    if not math.isfinite(max_sec) or max_sec < 0:
        raise ValueError("max_sec must be finite and non-negative")
    if abort_fn is not None and abort_fn():
        return {"ok": False, "aborted": True, "reason": "user_takeover", "descend_sec": 0.0}
    gw = focus_game()
    img = capture_client(gw=gw)
    hud = vision.check_hud_state(img)
    state = detect_mount_state(img, hud)
    was_flying = {"flying": True, "on_foot": False, "unknown": None}[state]
    deadline = time.monotonic() + max_sec
    held = 0.0
    settled_streak = 0
    reason = "mount_state_unknown"
    while state == "flying":
        if abort_fn is not None and abort_fn():
            reason = "user_takeover"
            break
        pulse = min(0.65, deadline - time.monotonic())
        if pulse <= 0:
            reason = "descent_timeout"
            break
        ctl.hold_keys(["ctrl"], pulse)
        held += pulse
        prev_img, img = img, capture_client(gw=gw)
        hud = vision.check_hud_state(img)
        state = detect_mount_state(img, hud)
        if state == "flying":
            diff = vision.frame_diff(prev_img, img, roi=(280, 560, 1640, 920))
            settled_streak = settled_streak + 1 if diff < 3.0 else 0
            if settled_streak >= 2:
                reason = "check_ground_contact" if dismount else "viewport_settled"
                break
    if state == "on_foot":
        reason = "on_foot"
    return {
        "ok": reason in ("on_foot", "viewport_settled"),
        "reason": reason,
        "aborted": reason == "user_takeover",
        "was_flying": was_flying,
        "dismounted": state == "on_foot" and was_flying is True,
        "descend_sec": round(held, 2),
        "hud": hud,
    }


def fly_to_bearing(
    target_bearing: float,
    fly_sec: float = 2.4,
    climb_sec: float = 2.5,
    boost: bool = True,
    land: bool = False,
    abort_fn=None,
) -> Dict[str, object]:
    """3D flight navigation: auto-summon flying mount (T), climb vertically (Space, never S), align compass, and cruise.

    If blocked by a cliff or canopy (minimap diff < 2.5), climbs vertically with Space instead of sidestepping.
    Set ``land=True`` to request descent and surface an unverified landing to the caller.
    """
    from . import nav

    if abort_fn is not None and abort_fn():
        return {"ok": False, "aborted": True, "reason": "user_takeover"}
    gw = focus_game()
    img0 = capture_client(gw=gw)
    hud0 = vision.check_hud_state(img0)
    took_off = False
    state = detect_mount_state(img0, hud0)
    if state == "unknown":
        return {"ok": False, "reason": "mount_state_unknown", "hud_after": hud0}
    if state == "on_foot":
        if abort_fn is not None and abort_fn():
            return {"ok": False, "aborted": True, "reason": "user_takeover"}
        ctl.tap("t", hold=0.06, after=1.05)
        img = capture_client(gw=gw)
        hud = vision.check_hud_state(img)
        if detect_mount_state(img, hud) != "flying":
            return {"ok": False, "reason": "takeoff_unconfirmed", "hud_after": hud}
        took_off = True

    # Align compass cleanly first so any forward+up climb heads straight toward target_bearing
    align_res = nav.approach_poi(
        target_bearing=target_bearing,
        walk_sec=0.25,
        sprint=False,
        spam_f=False,
        unstuck=False,
        abort_fn=abort_fn,
    )
    if align_res.get("aborted"):
        return {"ok": False, "aborted": True, "reason": "user_takeover", "align": align_res}
    if not align_res["hud_after"]["in_world_hud"]:
        return {"ok": False, "reason": "world_hud_lost", "hud_after": align_res["hud_after"]}

    # In Azur Promilia, Space alone rises slowly while W+Space climbs steeply at ~730 speed.
    # Start with a brief vertical Space lift, then hold W+Space to clear cliffs/canopies along target_bearing.
    if climb_sec > 0.05:
        vert_sec = min(1.0, float(climb_sec) * 0.35)
        fwd_climb_sec = max(0.0, float(climb_sec) - vert_sec)
        if vert_sec > 0.05:
            ctl.hold_keys(["space"], vert_sec)
        if fwd_climb_sec > 0.05:
            ctl.hold_keys(["w", "space"], fwd_climb_sec)
        time.sleep(0.08)

    remaining = max(0.0, float(fly_sec))
    prev_img = capture_client(gw=gw)
    hp_start = float(vision.check_hud_state(prev_img).get("hp_bright_ratio", 0.0))
    climbs_unstuck = 0
    aborted = False
    aborted_hazard = False
    while remaining > 0.05:
        if abort_fn is not None and abort_fn():
            aborted = True
            break
        seg = min(1.8 if boost else 0.65, remaining)
        keys = ["w", "shift"] if boost else ["w"]
        ctl.hold_keys(keys, seg)
        remaining -= seg
        cur_img = capture_client(gw=gw)
        cur_hud = vision.check_hud_state(cur_img)
        if not cur_hud["in_world_hud"]:
            return {"ok": False, "reason": "world_hud_lost", "hud_after": cur_hud}
        cur_hp = float(cur_hud.get("hp_bright_ratio", 0.0))
        if cur_hud.get("hazard_vignette") or (
            hp_start > 0.25 and (hp_start - cur_hp) > 0.16 and not cur_hud.get("in_combat")
        ):
            aborted_hazard = True
            break
        mm_diff = vision.frame_diff(prev_img, cur_img, roi=(65, 45, 220, 198))
        prev_img = cur_img
        if mm_diff < 2.5 and remaining > 0.25:
            # Blocked by cliff wall -> lift with Space then climb diagonally with W+Space (never press S!)
            climbs_unstuck += 1
            rise = min(1.4, remaining)
            ctl.hold_keys(["space"], rise)
            remaining -= rise
            climb = min(1.8, remaining)
            if climb > 0.05:
                if abort_fn is not None and abort_fn():
                    aborted = True
                    break
                ctl.hold_keys(["w", "space"], climb)
                remaining -= climb
            prev_img = capture_client(gw=gw)

    land_res = safe_land(dismount=True, abort_fn=abort_fn) if (land and not aborted and not aborted_hazard) else None
    img_end = capture_client(gw=gw)
    reason = land_res["reason"] if land_res else "cruise_complete"
    if aborted:
        reason = "user_takeover"
    elif aborted_hazard:
        reason = "hazard_vignette"
    final_hud = vision.check_hud_state(img_end)
    if reason == "cruise_complete" and not final_hud["in_world_hud"]:
        reason = "world_hud_lost"
    return {
        "ok": reason == "cruise_complete" or bool(land_res and land_res["ok"]),
        "aborted": aborted or bool(land_res and land_res.get("aborted")),
        "reason": reason,
        "aborted_hazard": aborted_hazard,
        "took_off": took_off,
        "target_bearing": target_bearing,
        "heading_before": align_res.get("heading_before"),
        "turned_dx": align_res.get("turned_dx"),
        "climbs_unstuck": climbs_unstuck,
        "landed": land_res,
        "hud_after": final_hud,
        "pois_after": minimap.detect_minimap_pois(img_end),
    }


__all__ = [
    "detect_mount_state",
    "fly_to_bearing",
    "safe_land",
]
