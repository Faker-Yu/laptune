import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
from smart_car_studio.alignment import fit_affine
from smart_car_studio.metrics import compute_metrics
from smart_car_studio.schemas import validate_run
from smart_car_studio.trajectory import extract_trajectory, homography, project
from smart_car_studio.cases import evaluate_desktop_cases


RUN = ROOT / "examples" / "run-0001"


class StudioTests(unittest.TestCase):
    def test_run_is_valid(self):
        result = validate_run(RUN)
        self.assertTrue(result["valid"], result["errors"])

    def test_metrics(self):
        result = compute_metrics(RUN)
        self.assertEqual(result["run_id"], "run-0001")
        self.assertGreater(result["overhead_samples"], 0)
        self.assertLess(result["speed_error_rms"], 0.5)

    def test_affine_alignment(self):
        result = fit_affine([(0, 1), (1, 3), (2, 5)])
        self.assertAlmostEqual(result["scale"], 2)
        self.assertAlmostEqual(result["offset"], 1)

    def test_homography_and_trajectory(self):
        matrix = homography([(0, 0), (1, 0), (1, 1), (0, 1)], [(0, 0), (2, 0), (2, 2), (0, 2)])
        self.assertAlmostEqual(project(matrix, (0.5, 0.5))[0], 1)
        rows = extract_trajectory([
            {"time": 0, "image_x": 0, "image_y": 0},
            {"time": 1, "image_x": 1, "image_y": 0},
        ], {"homography": matrix})
        self.assertAlmostEqual(rows[1]["world_x"], 2)
        self.assertAlmostEqual(rows[1]["velocity_estimate"], 2)

    def test_twenty_desktop_cases_are_deterministic(self):
        results = evaluate_desktop_cases()
        self.assertEqual(len(results), 20)
        self.assertTrue(all(item["has_rollback"] for item in results))
        self.assertTrue(any(item["recommended_action"] == "NEED_DATA" for item in results))
        self.assertTrue(any(item["recommended_action"] == "OPTIMIZE_FIXED_STRUCTURE" for item in results))


if __name__ == "__main__":
    unittest.main()
