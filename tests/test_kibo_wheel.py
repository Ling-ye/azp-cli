from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from azp import actions, backend, kibo_wheel, nav, poi_hunter, vision


def wheel_frame(*, missing=(), banner=True):
    frame = Image.new("RGB", (1280, 720), (23, 44, 61))
    draw = ImageDraw.Draw(frame)
    if banner:
        draw.rectangle((450, 148, 830, 172), fill=(223, 227, 229))
    badges = {
        "fire": (639, 257, (236, 127, 127)),
        "earth": (739, 310, (205, 155, 119)),
        "wind": (527, 310, (236, 159, 91)),
        "wind_light": (550, 310, (220, 204, 112)),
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
            self.assertEqual(result["elements"]["wind"], (807, 438))
            self.assertEqual(result["elements"]["dark"], result["elements"]["thunder"])
            self.assertEqual(len(result["elements"]), 9)

    def test_missing_badge_never_falls_back_to_legacy_slot(self):
        for missing in (("thunder",), ("dark",)):
            result = kibo_wheel.inspect_wheel(wheel_frame(missing=missing))
            self.assertTrue(result["ok"])
            self.assertNotIn("thunder", result["elements"])
            self.assertNotIn("dark", result["elements"])

    def test_wind_requires_both_badges_and_does_not_replace_baseline(self):
        for badge in ("wind", "wind_light"):
            result = kibo_wheel.inspect_wheel(wheel_frame(missing=(badge,)))
            self.assertTrue(result["ok"])
            self.assertNotIn("wind", result["elements"])
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame(missing=("fire", "ice", "grass")))["ok"])

    def test_rejects_non_wheel_and_unsupported_aspect(self):
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame(banner=False))["ok"])
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame().resize((1600, 1000)))["ok"])
        self.assertFalse(kibo_wheel.inspect_wheel(wheel_frame(missing=("dark", "ice", "earth")))["ok"])


class FlightPuzzleHintTests(unittest.TestCase):
    def frame(self, *, flight=True, hud=True, core=True, ring="full"):
        frame = Image.new("RGB", (1920, 1080), (33, 45, 36))
        d = ImageDraw.Draw(frame)
        if hud:
            d.rectangle((830, 996, 1089, 1005), fill="white")
            d.rectangle((1158, 972, 1179, 1024), fill="white")
        if flight:
            d.rectangle((1812, 591, 1863, 609), fill="white")
        if ring == "full":
            d.ellipse((1799, 946, 1879, 1026), outline=(245, 249, 153), width=4)
        elif ring == "partial":
            d.arc((1799, 946, 1879, 1026), 0, 110, fill=(245, 249, 153), width=6)
        if core:
            d.ellipse((1824, 972, 1854, 1000), fill=(70, 159, 223))
        return frame

    def test_tracks_normalized_flight_indicator(self):
        frame = self.frame()
        for img in (frame, frame.resize((1280, 720))):
            hud = vision.check_hud_state(img)
            self.assertTrue(hud["is_flying"])
            self.assertTrue(hud["near_kibo_puzzle"])

    def test_no_activation_on_scenery_or_ground_skill(self):
        for variant in ({"ring": "partial"}, {"core": False}, {"flight": False}, {"hud": False}):
            with self.subTest(variant=variant):
                self.assertFalse(vision.check_hud_state(self.frame(**variant))["near_kibo_puzzle"])


class WheelActionTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.window = object()
        for patcher in (
            patch.object(actions.backends, "get_active_backend", return_value=self.backend),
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
        self.assertTrue(result["cast_dispatched"])
        self.assertFalse(result["puzzle_verified"])
        self.backend.key_press.assert_called_once_with("q", hold=.85, after=.45, gw=self.window)
        self.backend.click.assert_called_once_with(960, 664, hold=.08, gw=self.window)

    def test_waits_for_delayed_cloud_wheel_without_second_key(self):
        closed = wheel_frame(banner=False)
        opened = wheel_frame()
        with patch.object(actions, "capture_client", side_effect=[closed, closed, opened, opened]):
            result = actions.kibo_puzzle("fire")
        self.assertTrue(result["cast_dispatched"])
        self.backend.key_press.assert_called_once()
        self.backend.click.assert_called_once_with(958, 360, hold=.08, gw=self.window)

    def test_pulsing_hint_gets_one_more_observation_before_opening(self):
        closed = wheel_frame(banner=False)
        opened = wheel_frame()
        with patch.object(actions, "capture_client", side_effect=[closed, closed, opened, opened]), patch.object(
            actions.vision, "check_hud_state", side_effect=[
                {"in_world_hud": True, "near_kibo_puzzle": False},
                {"in_world_hud": True, "near_kibo_puzzle": True},
            ]
        ):
            result = actions.kibo_puzzle("dark")
        self.assertTrue(result["cast_dispatched"])
        self.backend.key_press.assert_called_once()
        self.backend.click.assert_called_once_with(960, 664, hold=.08, gw=self.window)

    def test_menu_never_sends_q_or_retries(self):
        with patch.object(actions, "capture_client", return_value=wheel_frame(banner=False)) as capture, patch.object(
            actions.vision, "check_hud_state", return_value={"in_world_hud": False, "near_kibo_puzzle": False}
        ):
            result = actions.kibo_puzzle("dark")
        self.assertEqual(result["reason"], "not_on_kibo_puzzle")
        capture.assert_called_once()
        self.backend.key_press.assert_not_called()
        self.backend.click.assert_not_called()

    def test_missing_wheel_stops_after_bounded_captures(self):
        with patch.object(actions, "capture_client", return_value=wheel_frame(banner=False)) as capture:
            result = actions.kibo_puzzle("fire")
        self.assertEqual(result["reason"], "wheel_banner_not_detected")
        self.assertEqual(capture.call_count, 5)
        self.backend.key_press.assert_called_once()
        self.backend.click.assert_not_called()

    def test_explicit_cloud_wind_clicks_only_the_verified_card(self):
        with patch.object(actions, "capture_client", return_value=wheel_frame()):
            result = actions.kibo_puzzle("wind")
        self.assertTrue(result["cast_dispatched"])
        self.assertFalse(result["puzzle_verified"])
        self.backend.key_press.assert_not_called()
        self.backend.click.assert_called_once_with(807, 438, hold=.08, gw=self.window)

    def test_explicit_cloud_dark_uses_the_verified_shared_card(self):
        with patch.object(actions, "capture_client", return_value=wheel_frame()):
            result = actions.kibo_puzzle("dark")
        self.assertTrue(result["cast_dispatched"])
        self.backend.click.assert_called_once_with(960, 664, hold=.08, gw=self.window)

    def test_uncalibrated_pc_wind_does_not_take_focus_or_send_input(self):
        with patch.object(actions.backends, "get_active_backend", return_value=None), patch.object(actions, "ensure_focus") as focus:
            result = actions.kibo_puzzle("wind")
        self.assertEqual(result["reason"], "element_not_calibrated_for_pc")
        focus.assert_not_called()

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


    def test_cloud_poi_hunter_does_not_cast_or_claim_without_review(self):
        entry = {}
        state = poi_hunter._HuntState()
        with patch.object(backend, "is_cloud_active", return_value=True), patch.object(
            poi_hunter.ctl, "tap"
        ) as tap, patch.object(actions, "interact_spam") as interact:
            poi_hunter._handle_puzzle_step(self.window, state, entry, None, 1)
        tap.assert_not_called()
        interact.assert_not_called()
        self.assertEqual(state.stats["puzzles_solved"], 0)
        self.assertEqual(entry["result"]["blocked"], "manual_puzzle_confirmation_required")


class WheelCliTests(unittest.TestCase):
    def test_saved_frame_skips_cloud_initialization(self):
        import contextlib
        import io
        import json
        import tempfile
        from pathlib import Path

        from azp import cli

        with tempfile.TemporaryDirectory() as directory:
            frame = Path(directory) / "wheel.png"
            wheel_frame().save(frame)
            argv = ["azp", "--backend", "cloud", "kibo-wheel", "--frame", str(frame)]
            out = io.StringIO()
            with patch("sys.argv", argv), patch.object(cli, "_open_cloud") as open_cloud, contextlib.redirect_stdout(out):
                cli.main()
        open_cloud.assert_not_called()
        self.assertIn("wind", json.loads(out.getvalue())["elements"])


if __name__ == "__main__":
    unittest.main()
