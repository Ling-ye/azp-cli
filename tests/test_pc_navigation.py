"""PC input and flight regressions. Run with python -m unittest discover -s tests."""
import argparse
import runpy
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, call, patch

from azp import input_ctl as ctl, nav, navmesh


FLIGHT = {"in_world_hud": True, "is_flying": True}
AMBIGUOUS = {"in_world_hud": True, "is_flying": False}
MENU = {"in_world_hud": False, "is_flying": False}


class FlightTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.focus = stack.enter_context(patch.object(nav, "focus_game"))
        stack.enter_context(patch.object(nav, "capture_client"))
        self.hud = stack.enter_context(patch.object(nav.vision, "check_hud_state", return_value=FLIGHT))
        self.diff = stack.enter_context(patch.object(nav.vision, "frame_diff", return_value=0.0))
        stack.enter_context(patch.object(nav.ocr_tpl, "is_ocr_available", return_value=True))
        self.ocr = stack.enter_context(patch.object(nav.ocr_tpl, "ocr_roi", return_value={"items": []}))
        self.hold = stack.enter_context(patch.object(ctl, "hold_keys"))
        self.tap = stack.enter_context(patch.object(ctl, "tap"))
        self.align = stack.enter_context(patch.object(nav, "approach_poi", return_value={"hud_after": FLIGHT}))
        stack.enter_context(patch.object(nav, "detect_minimap_pois", return_value=[]))

    def test_nonworld_or_missing_hints_do_not_trigger_input(self):
        for hud in (MENU, AMBIGUOUS):
            with self.subTest(hud=hud):
                self.hud.return_value = hud
                for result in (nav.safe_land(), nav.fly_to_bearing(90)):
                    self.assertFalse(result["ok"])
                    self.assertEqual(result["reason"], "mount_state_unknown")
        self.hold.assert_not_called()
        self.tap.assert_not_called()

    def test_recognizes_flight_even_if_fast_hud_hint_is_missing(self):
        self.ocr.return_value = {"items": [{"text": "降低高度 Ctrl"}]}
        self.assertEqual(nav.detect_mount_state(None, AMBIGUOUS), "flying")

    def test_takeoff_is_verified_before_sending_movement(self):
        self.hud.return_value = AMBIGUOUS
        self.ocr.side_effect = [
            {"items": [{"text": "骑乘 T"}, {"text": "开启骑乘轮盘 长按"}]}, {"items": []}
        ]
        result = nav.fly_to_bearing(90)
        self.assertEqual(result["reason"], "takeoff_unconfirmed")
        self.tap.assert_called_once_with("t", hold=0.06, after=1.05)
        self.hold.assert_not_called()
        self.align.assert_not_called()

    def test_timeout_caps_last_pulse_and_preserves_mount(self):
        with patch.object(nav.time, "monotonic", side_effect=[10.0, 10.0, 10.25]):
            result = nav.safe_land(max_sec=0.25)
        self.hold.assert_called_once_with(["ctrl"], 0.25)
        self.assertEqual(result["reason"], "descent_timeout")
        self.assertFalse(result["ok"])
        self.tap.assert_not_called()

    def test_still_view_requires_contact_check_except_for_explicit_hover(self):
        for dismount, expected in ((True, "check_ground_contact"), (False, "viewport_settled")):
            with self.subTest(dismount=dismount):
                result = nav.safe_land(dismount=dismount)
                self.assertEqual(result["reason"], expected)
                self.assertEqual(result["ok"], not dismount)
                self.assertFalse(result["dismounted"])
        self.tap.assert_not_called()

    def test_missing_hint_mid_descent_is_not_a_landing(self):
        self.hud.side_effect = [FLIGHT, AMBIGUOUS]
        result = nav.safe_land()
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "mount_state_unknown")
        self.tap.assert_not_called()

    def test_on_foot_controls_confirm_end_of_flight(self):
        self.hud.side_effect = [FLIGHT, AMBIGUOUS]
        self.ocr.return_value = {"items": [{"text": "骑乘"}, {"text": "开启骑乘轮盘长按"}]}
        result = nav.safe_land()
        self.assertTrue(result["ok"] and result["dismounted"])
        self.tap.assert_not_called()

    def test_lost_world_hud_stops_cruise_and_skips_landing(self):
        self.hud.side_effect = [FLIGHT, FLIGHT, MENU]
        result = nav.fly_to_bearing(90, fly_sec=2, climb_sec=0, boost=False, land=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "world_hud_lost")
        self.hold.assert_called_once_with(["w"], 0.65)
        self.tap.assert_not_called()

    def test_short_recovery_fits_cruise_budget(self):
        result = nav.fly_to_bearing(90, fly_sec=1, climb_sec=0, boost=False)
        self.assertTrue(result["ok"])
        self.assertEqual(result["climbs_unstuck"], 1)
        self.assertEqual([c.args[0] for c in self.hold.call_args_list], [["w"], ["space"]])
        self.assertAlmostEqual(sum(c.args[1] for c in self.hold.call_args_list), 1.0)

    def test_flight_propagates_unconfirmed_landing(self):
        result = nav.fly_to_bearing(90, fly_sec=0, climb_sec=0, land=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "check_ground_contact")

    def test_takeover_precedes_focus_and_input(self):
        for result in (nav.safe_land(abort_fn=lambda: True), nav.fly_to_bearing(0, abort_fn=lambda: True)):
            self.assertTrue(result["aborted"])
        self.focus.assert_not_called()
        self.hold.assert_not_called()
        self.tap.assert_not_called()

    def test_costmap_stops_after_failed_flight_leg(self):
        cmap = Mock(px_per_sec=30)
        cmap.find_path.return_value = {"ok": True, "segments": [{"bearing_deg": 90, "dist_px": 100}]}
        self.hud.return_value = MENU
        with patch.object(navmesh, "find_game_window"), patch.object(nav.actions, "toggle_mount") as toggle:
            result = navmesh.navigate_with_costmap(cmap, (100, 0), start_xy=(0, 0), mode="fly")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "mount_state_unknown")
        cmap.localize_minimap.assert_not_called()
        toggle.assert_not_called()
        self.tap.assert_not_called()

    def test_costmap_does_not_record_predicted_arrival_after_losing_position(self):
        cmap = Mock(px_per_sec=30)
        cmap.find_path.return_value = {"ok": True, "segments": [{"bearing_deg": 90, "dist_px": 40}]}
        cmap.localize_minimap.return_value = {"ok": False}
        with patch.object(navmesh, "find_game_window"), patch.object(navmesh, "capture_client"), \
             patch.object(nav, "fly_to_bearing", return_value={"ok": True, "hud_after": FLIGHT}):
            result = navmesh.navigate_with_costmap(cmap, (40, 0), start_xy=(0, 0), mode="fly")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "flight_position_unconfirmed")
        self.assertEqual(result["cur_xy"], [0, 0])
        cmap.memory.record_passable.assert_not_called()


class InputTests(unittest.TestCase):
    def test_invalid_chord_is_rejected_before_focusing(self):
        cli = runpy.run_path(str(Path(__file__).resolve().parents[1] / "azp.py"))
        for chord in ("w+missing", "ctrl+lctrl"):
            args = argparse.Namespace(key=chord, repeat=1, hold=0.5, interval=0.1)
            with patch.dict(cli["cmd_key"].__globals__, focus_game=Mock()) as namespace:
                with self.assertRaises(ValueError):
                    cli["cmd_key"](args)
                namespace["focus_game"].assert_not_called()

    def test_rejected_second_key_releases_only_pressed_keys(self):
        with patch.object(ctl, "key_down", side_effect=[None, OSError()]), patch.object(ctl, "key_up") as up:
            with self.assertRaises(OSError):
                ctl.hold_keys(["w", "space"], 1)
        up.assert_called_once_with("w")

    def test_interrupt_releases_combination_in_reverse_order(self):
        with patch.object(ctl, "key_down"), patch.object(ctl, "key_up") as up, \
             patch.object(ctl.time, "sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ctl.hold_keys(["w", "space"], 1)
        self.assertEqual(up.call_args_list, [call("space"), call("w")])

    def test_windows_input_rejection_is_reported(self):
        with patch.object(ctl.user32, "SendInput", return_value=0):
            with self.assertRaisesRegex(OSError, "0/1"):
                ctl.key_down("w")
