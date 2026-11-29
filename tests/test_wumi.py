from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image, ImageDraw

from azp.wumi import receipt


ROOT = Path(__file__).resolve().parents[1]


class WumiReceiptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        before, after = (self.base / "before.png", self.base / "after.png")
        Image.new("RGB", (3, 3), "white").save(before)
        Image.new("RGB", (3, 3), "black").save(after)
        self.args = dict(site="W12", observation="discovery",
                         before_region="Wolf Plain", after_region="Wolf Plain",
                         before_count="3/11", after_count="4/11",
                         before_frame=str(before), after_frame=str(after))

    def run_receipt(self, **changes):
        return receipt(**(self.args | changes))

    def test_verified_exact_increment(self):
        self.assertEqual(self.run_receipt()["verified_new"], 1)
        self.assertEqual(self.run_receipt()["status"], "found")

    def test_empty_site_is_not_new(self):
        r = self.run_receipt(observation="empty-site", after_count="3/11")
        self.assertEqual((r["status"], r["verified_new"]), ("empty_site", 0))
        self.assertEqual(self.run_receipt(observation="empty-site")["status"], "unverified")

    def test_counter_increase_without_discovery_is_unverified(self):
        self.assertEqual(self.run_receipt(observation="unverified")["verified_new"], 0)

    def test_regional_counter_not_rounded_exploration_percentage(self):
        def make_panel(name, percentage, count):
            frame = Image.new("RGB", (220, 75), "white")
            ImageDraw.Draw(frame).text(
                (10, 12), f"Exploration: {percentage}%\nWumi: {count}", fill="black"
            )
            path = self.base / name
            frame.save(path)
            return str(path)

        before = make_panel("ten.png", 70, "10/11")
        after = make_panel("eleven.png", 70, "11/11")
        unrelated = make_panel("other-progress.png", 71, "10/11")
        accepted = self.run_receipt(before_frame=before, after_frame=after,
                                    before_count="10/11", after_count="11/11")
        rejected = self.run_receipt(before_frame=before, after_frame=unrelated,
                                    before_count="10/11", after_count="10/11")
        self.assertEqual((accepted["status"], accepted["verified_new"]), ("found", 1))
        self.assertEqual((rejected["status"], rejected["verified_new"]), ("unverified", 0))

    def test_evidence_and_region_gates(self):
        cases = [
            ({"after_frame": None}, "missing_reviewed_evidence"),
            ({"after_frame": str(self.base / "absent.png")}, "unreadable_frame"),
            ({"after_region": "Other"}, "region_mismatch"),
            ({"after_count": "12/11"}, "invalid_count"),
            ({"after_count": "4/12"}, "regional_total_changed"),
            ({"after_count": "5/11"}, "counter_does_not_match_observation"),
            ({"after_count": "3/11"}, "counter_does_not_match_observation"),
        ]
        for changes, reason in cases:
            with self.subTest(changes=changes):
                r = self.run_receipt(**changes)
                self.assertEqual((r["status"], r["verified_new"], r["reason"]),
                                 ("unverified", 0, reason))

    def test_duplicate_pixels_with_different_png_encoding_is_not_fresh(self):
        clone = self.base / "clone.png"
        Image.new("RGBA", (3, 3), "white").save(clone, compress_level=0)
        self.assertEqual(self.run_receipt(after_frame=str(clone))["reason"], "duplicate_frame")

    def test_command_with_cloud_backend_never_needs_existing_window(self):
        argv = [sys.executable, "azp.py", "--backend", "cloud", "wumi-receipt"]
        for key, value in self.args.items():
            argv.extend(["--" + key.replace("_", "-"), value])
        env = os.environ | {"AZP_CLOUD_AUTO_LAUNCH": "0",
                            "AZP_CLOUD_EXE": str(self.base / "does-not-exist.exe")}
        result = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True,
                                text=True, encoding="utf-8", check=True, timeout=20)
        self.assertEqual(json.loads(result.stdout)["verified_new"], 1)


if __name__ == "__main__":
    unittest.main()
