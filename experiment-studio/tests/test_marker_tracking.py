import math
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.marker_tracking import (  # noqa: E402
    DEFAULT_MARKER_ID,
    ObservationConfig,
    build_metrics_input,
    detect_marker_corners,
    generate_marker_ground_truth,
    observe_marker,
    process_marker_observations,
)


class MarkerTrackingTests(unittest.TestCase):
    @staticmethod
    def _inverse(matrix):
        a, b, c = matrix[0]
        d, e, f = matrix[1]
        g, h, i = matrix[2]
        det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
        return [
            [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
            [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
            [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
        ]

    def test_default_id_and_observation_has_no_ground_truth_fields(self):
        truth = generate_marker_ground_truth(
            [{"time": 0.0, "center_x": 1.0, "center_y": 2.0, "heading": 0.2}]
        )[0]
        observation = observe_marker(truth, [[1, 0, 0], [0, 1, 0], [0, 0, 1]])
        self.assertEqual(DEFAULT_MARKER_ID, 23)
        self.assertEqual(observation["expected_marker_id"], 23)
        self.assertNotIn("ground_truth_corners", observation)
        self.assertNotIn("ground_truth_center", observation)
        self.assertNotIn("ground_truth_heading", observation)

    def test_interval_anomaly_and_miss_break_velocity_chain(self):
        truth = generate_marker_ground_truth(
            [
                {"time": 0.0, "center_x": 0.0, "center_y": 0.0, "heading": 0.0},
                {"time": 0.1, "center_x": 0.1, "center_y": 0.0, "heading": 0.0},
                {"time": 0.2, "center_x": 0.2, "center_y": 0.0, "heading": 0.0},
                {"time": 0.5, "center_x": 0.5, "center_y": 0.0, "heading": 0.0},
            ]
        )
        observations = [
            observe_marker(item, [[10, 0, 0], [0, 10, 0], [0, 0, 1]])
            for item in truth
        ]
        observations[1]["corners"] = [None, None, None, None]
        result = process_marker_observations(
            observations,
            calibration={"homography": [[0.1, 0, 0], [0, 0.1, 0], [0, 0, 1]]},
            max_gap_s=0.2,
        )
        self.assertIsNone(result["trajectory"][2]["velocity_estimate"])
        self.assertIsNone(result["trajectory"][3]["velocity_estimate"])
        self.assertIn("interval_anomaly", result["trajectory"][3]["anomalies"])
        self.assertTrue(any(item["type"] == "interval_anomaly" for item in result["anomalies"]))

    def test_rotated_perspective_calibration_transforms_corners_before_pose(self):
        homography = [[100.0, 10.0, 20.0], [5.0, 80.0, 30.0], [0.01, 0.02, 1.0]]
        truth = generate_marker_ground_truth(
            [{"time": 0.0, "center_x": 1.0, "center_y": 2.0, "heading": 0.4}]
        )[0]
        observation = observe_marker(truth, homography)
        result = process_marker_observations(
            [observation],
            calibration={"homography": self._inverse(homography)},
        )
        row = result["trajectory"][0]
        self.assertAlmostEqual(row["world_x"], 1.0, places=7)
        self.assertAlmostEqual(row["world_y"], 2.0, places=7)
        self.assertAlmostEqual(row["world_heading"], 0.4, places=7)
        self.assertEqual(set(row) & {"ground_truth_corners", "ground_truth_center", "ground_truth_heading"}, set())

    def test_ground_truth_projection_and_corner_detection_without_opencv(self):
        truth = generate_marker_ground_truth(
            [{"time": 0.0, "center_x": 1.0, "center_y": 2.0, "heading": math.pi / 2}]
        )[0]
        observation = observe_marker(
            truth,
            [[10, 0, 100], [0, 10, 50], [0, 0, 1]],
        )
        detected = detect_marker_corners(observation)
        self.assertEqual(detected["status"], "detected")
        self.assertAlmostEqual(detected["center_x"], 110.0)
        self.assertAlmostEqual(detected["center_y"], 70.0)

    def test_noise_occlusion_miss_and_wrong_id_are_retained(self):
        truth = generate_marker_ground_truth(
            [
                {"time": index * 0.1, "center_x": index, "center_y": 0, "heading": 0, "frame_index": index}
                for index in range(4)
            ]
        )
        config = ObservationConfig(
            noise_px=1.0,
            occlusion_probability=1.0,
            miss_probability=0.0,
            wrong_id_probability=1.0,
            seed=7,
        )
        observation = observe_marker(truth[0], [[1, 0, 0], [0, 1, 0], [0, 0, 1]], config)
        detected = detect_marker_corners(observation)
        self.assertIn("occlusion", detected["anomalies"])
        self.assertIn("wrong_id", detected["anomalies"])
        self.assertIsNone(detected["center_x"])

        missed = observe_marker(
            truth[1],
            [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
            ObservationConfig(miss_probability=1.0),
        )
        self.assertEqual(detect_marker_corners(missed)["status"], "not_detected")

    def test_calibration_missing_and_interval_anomaly_not_repaired(self):
        truth = generate_marker_ground_truth(
            [
                {"time": 0.0, "center_x": 0, "center_y": 0, "heading": 0},
                {"time": 0.5, "center_x": 1, "center_y": 0, "heading": 0},
            ]
        )
        observations = [
            observe_marker(item, [[10, 0, 0], [0, 10, 0], [0, 0, 1]])
            for item in truth
        ]
        result = process_marker_observations(observations, calibration=None, max_gap_s=0.2)
        self.assertIsNone(result["trajectory"][0]["world_x"])
        self.assertIn("calibration_missing", result["trajectory"][0]["anomalies"])
        self.assertTrue(any(item["type"] == "interval_anomaly" for item in result["anomalies"]))
        metrics_rows = build_metrics_input(result)
        self.assertEqual(len(metrics_rows), 2)
        self.assertIn("detection_status", metrics_rows[0])

    def test_calibrated_world_center_heading_and_speed(self):
        truth = generate_marker_ground_truth(
            [
                {"time": 0.0, "center_x": 0.0, "center_y": 0.0, "heading": 0},
                {"time": 0.1, "center_x": 0.2, "center_y": 0.0, "heading": 0},
            ]
        )
        observations = [
            observe_marker(item, [[10, 0, 100], [0, 10, 50], [0, 0, 1]])
            for item in truth
        ]
        result = process_marker_observations(
            observations,
            calibration={"homography": [[0.1, 0, -10], [0, 0.1, -5], [0, 0, 1]]},
        )
        self.assertAlmostEqual(result["trajectory"][1]["world_x"], 0.2)
        self.assertAlmostEqual(result["trajectory"][1]["velocity_estimate"], 2.0)
        self.assertAlmostEqual(result["trajectory"][1]["world_heading"], 0.0)


if __name__ == "__main__":
    unittest.main()
