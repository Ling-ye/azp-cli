from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from azp import actions, kibo_wheel, nav


def wheel_frame(*, missing=(), banner=True):
    frame = Image.new("RGB", (1280, 720), (23, 44, 61))
    draw = ImageDraw.Draw(frame)
    if banner:
        draw.rectangle((450, 148, 830, 172), fill=(223, 227, 229))
    badges = {
        "fire": (639, 257, (236, 127, 127)),
        "earth": (739, 310, (205, 155, 119)),
        "grass": (434, 364, (164, 213, 96)),
        "ice": (640, 364, (137, 211, 211)),
        "water": (845, 364, (132, 193, 243)),
        "light": (739, 419, (220, 204, 112)),
        "thunder": (650, 473, (140, 157, 241)),
        "dark": (628, 473, (153, 128, 198)),
    }
    for name, (x, y, color) in badges.items():
        if name not in missing:
            draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill=color)
    return frame


class WheelVisionTests(unittest.TestCase):
    def test_custom_layout_and_scaling(self):
        for frame in (wheel_frame(), wheel_frame().resize((1920, 1080))):
            result = kibo_wheel.inspect_wheel(frame)
            self.assertTrue(result["ok"])
            self.assertEqual(result["elements"]["thunder"], (960, 664))
            self.assertEqual(result["elements"]["water"], (1268, 520))
            self.assertEqual(result["elements"]["light"], (1108, 598))
            self.assertEqual(len(result["elements"]), 7)

    def test_missing_badge_never_falls_back_to_legacy_slot(self):
        for missing in (("thunder",), ("dark",)):
            result = kibo_wheel.inspect_wheel(wheel_frame(missing=missing))
            self.assertTrue(result["ok"])
            self.assertNotIn("thunder", result["elements"])

    def test_rejects_non_wheel_and_unsupported_aspect(self):
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame(banner=False))["ok"])
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame().resize((1600, 1000)))["ok"])
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame(missing=("dark", "ice", "earth")))["ok"])


class WheelActionTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.window = object()
        for patcher in (
            patch.object(actions.cloud, "get_active_cloud_backend", return_value=self.backend),
            patch.object(actions, "ensure_focus", return_value=self.window),
            patch.object(actions.vision, "check_hud_state", return_value={"in_world_hud": True, "near_kibo_puzzle": True}),
            patch.object(actions.time, "sleep"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_opens_recognizes_and_clicks_bottom_center_once(self):
        frame = wheel_frame()
        with patch.object(actions, "capture_client", side_effect=[wheel_frame(banner=False), frame, frame]):
            result = actions.kibo_puzzle("thunder")
        self.assertTrue(result["ok"])
        self.backend.key_press.assert_called_once_with("q", hold=.85, after=.45, gw=self.window)
        self.backend.click.assert_called_once_with(960, 664, hold=.08, gw=self.window)

    def test_missing_badge_sends_no_click_or_unnecessary_key(self):
        with patch.object(actions, "capture_client", return_value=wheel_frame(missing=("thunder",))):
            result = actions.kibo_puzzle("thunder")
        self.assertEqual(result["reason"], "element_badge_not_confirmed")
        self.backend.key_press.assert_not_called()
        self.backend.click.assert_not_called()

    def test_changed_frame_stops_before_click(self):
        with patch.object(actions, "capture_client", side_effect=[wheel_frame(), wheel_frame(banner=False)]):
            result = actions.kibo_puzzle("thunder")
        self.assertEqual(result["reason"], "wheel_changed_before_click")
        self.backend.click.assert_not_called()

    def test_rejected_click_is_not_a_cast(self):
        self.backend.click.return_value = False
        with patch.object(actions, "capture_client", return_value=wheel_frame()):
            result = actions.kibo_puzzle("thunder")
        self.assertEqual(result["reason"], "wheel_click_not_sent")

    def test_auto_solver_does_not_retry_or_loot_when_layout_is_unknown(self):
        with patch.object(nav, "focus_game"), patch.object(actions, "kibo_puzzle", return_value={
            "ok": False, "reason": "unrecognized_wheel_layout"
        }) as cast, patch.object(actions, "interact_spam") as interact:
            result = nav.solve_puzzle_auto(elements=("thunder", "water"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["blocked"], "unrecognized_wheel_layout")
        cast.assert_called_once()
        interact.assert_not_called()


if __name__ == "__main__":
    unittest.main()
