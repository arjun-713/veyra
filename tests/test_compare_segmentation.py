"""Scoring shared by all compared networks, and their class lists."""

import json
import unittest
from pathlib import Path

import numpy as np

from datasets.common.taxonomy import PANDASET_LABELS
from scripts import compare_segmentation as compare

REPO = Path(__file__).resolve().parents[1]


class ScoringTests(unittest.TestCase):
    def test_scores_count_mistakes_that_matter_and_missing_answers(self):
        size = len(compare.NAMES)
        counts = np.zeros((size, size + 1), np.int64)
        road, vehicle = compare.NAMES.index("road"), compare.NAMES.index("vehicle")
        counts[road, road], counts[road, vehicle] = 90, 10
        counts[vehicle, vehicle], counts[vehicle, road] = 30, 10
        counts[vehicle, size] = 10
        result = compare.score(counts)
        self.assertEqual(result["points"], 150)
        self.assertEqual(result["accuracy"], 0.8)
        self.assertEqual(result["iou"], {"road": 0.8182, "vehicle": 0.5})
        self.assertEqual(result["mean_iou"], 0.6591)
        self.assertEqual(result["obstacle_called_ground"], 0.2)
        self.assertEqual(result["ground_called_obstacle"], 0.1)
        self.assertEqual(result["no_class"], 0.0667)

    def test_truth_and_predictions_agree_on_every_shared_class(self):
        for raw, veyra in PANDASET_LABELS.items():
            if compare.TRUTH[raw] >= 0:
                self.assertEqual(compare.TRUTH[raw], compare.PREDICTED[veyra], raw)

    def test_every_network_can_express_every_class(self):
        for design in (compare.KITTI, compare.NUSCENES, compare.SCALR_PLUS):
            reachable = set(compare.PREDICTED[list(design.class_to_veyra)])
            self.assertGreaterEqual(reachable, set(range(len(compare.NAMES))))

    def test_calibrated_intensity_has_the_wanted_statistics(self):
        shift, scale = compare.intensity_like(0.291, 0.155)
        mean, deviation = compare.PANDASET_INTENSITY
        self.assertAlmostEqual((mean - shift) / scale, 0.291)
        self.assertAlmostEqual(deviation / scale, 0.155)

    def test_model_manifests_pin_what_the_comparison_loads(self):
        for name in ("waffleiron-kitti", "waffleiron-nuscenes"):
            manifest = json.loads((REPO / f"configs/{name}-model.json").read_text())
            self.assertEqual(manifest["model"], f"{name}/ckpt_last.pth")
            self.assertEqual(set(manifest["members"]), set(manifest["files"]))


if __name__ == "__main__":
    unittest.main()
