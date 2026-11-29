from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from azp.map_register import register


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec("cv2"), "OpenCV is optional")
class MapRegisterTests(unittest.TestCase):
    def setUp(self):
        import cv2 as cv
        import numpy as np

        self.cv, self.np = cv, np
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / "reference.png"
        self.target = self.base / "target.png"
        self.map = self.feature_map(41)
        cv.imwrite(str(self.source), self.map)

    def feature_map(self, seed):
        cv, np = self.cv, self.np
        rng = np.random.default_rng(seed)
        # Stable irregular features across both axes; no real player/user images.
        canvas = np.full((480, 620), 24, np.uint8)
        for idx in range(210):
            x, y = rng.integers([22, 22], [597, 456])
            size, color = rng.integers([3, 60], [19, 240])
            cv.circle(canvas, (x, y), size, int(color), 1 + (idx % 3))
            cv.putText(canvas, f"{idx + seed}", (x - 8, y + 2),
                       cv.FONT_HERSHEY_SIMPLEX, .32, int(color), 1, cv.LINE_AA)
        return canvas

    def warp(self, matrix):
        cv = self.cv
        cv.imwrite(str(self.target), cv.warpAffine(self.map, matrix, (970, 780)))

    def test_scale_translation_and_absolute_crop_coordinates(self):
        self.warp(self.np.array([[1.25, 0, 54], [0, 1.25, 80]]))
        result = register(str(self.source), str(self.target), (350, 250),
                          source_crop=(15, 20, 600, 465), target_crop=(55, 60, 870, 700))
        self.assertTrue(result["ok"], result)
        self.assertAlmostEqual(result["target_point"][0], 491.5, delta=2)
        self.assertAlmostEqual(result["target_point"][1], 392.5, delta=2)
        self.assertEqual(result["coordinate_space"], "target_png_pixels")

    def test_unrelated_art_does_not_supply_position(self):
        self.cv.imwrite(str(self.target), self.feature_map(163))
        result = register(str(self.source), str(self.target), (350, 250))
        self.assertFalse(result["ok"], result)
        self.assertIsNone(result["target_point"])

    def test_rotated_map_is_not_north_up(self):
        self.warp(self.cv.getRotationMatrix2D((310, 240), 12, 1))
        result = register(str(self.source), str(self.target), (350, 250))
        self.assertEqual(result["reason"], "not_north_up", result)

    def test_bad_crop_and_out_of_view_target(self):
        self.warp(self.np.array([[1., 0, -140], [0, 1., 55]]))
        for source_crop, expected in [
            ((0, 0, 20, 20), "invalid_png_or_crop"), (None, "target_point_outside_crop"),
        ]:
            with self.subTest(crop=source_crop):
                result = register(str(self.source), str(self.target), (40, 250), source_crop=source_crop)
                self.assertEqual(result["reason"], expected, result)

    def test_local_cluster_cannot_supply_a_global_alignment(self):
        self.map[:180, :] = 0
        self.map[292:, :] = 0
        self.map[:, :247] = 0
        self.map[:, 376:] = 0
        self.cv.imwrite(str(self.source), self.map)
        self.warp(self.np.array([[1.1, 0, 40], [0, 1.1, 55]]))
        result = register(str(self.source), str(self.target), (410, 310))
        self.assertFalse(result["ok"], result)

    def test_cli_is_offline_even_under_cloud_selector(self):
        self.warp(self.np.array([[1., 0, 40], [0, 1., 55]]))
        env = os.environ | {"AZP_CLOUD_AUTO_LAUNCH": "0",
                            "AZP_CLOUD_EXE": str(self.base / "not-a-cloud-executable.exe")}
        argv = [sys.executable, "azp.py", "--backend", "cloud", "map-register",
                "--source", str(self.source), "--target", str(self.target),
                "--point", "350", "250"]
        result = subprocess.run(argv, cwd=ROOT, env=env, capture_output=True,
                                text=True, encoding="utf-8", check=True, timeout=20)
        self.assertTrue(json.loads(result.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
