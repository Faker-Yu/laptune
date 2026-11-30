import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.trajectory_video import (  # noqa: E402
    ColorShapeDetector,
    TrajectoryResult,
    dependency_diagnostics,
    detect_color_shape,
    load_manual_points,
    process_points,
    probe_video,
    write_result,
)


class TrajectoryVideoTests(unittest.TestCase):
    def test_dependency_diagnostics_are_explicit(self):
        result = dependency_diagnostics()
        self.assertEqual(set(result), {"opencv", "numpy", "pil"})
        for item in result.values():
            self.assertIn("available", item)
            self.assertIn("message", item)
            self.assertIn("install_hint", item)

    def test_stdlib_color_detector_finds_largest_component(self):
        frame = [[(0, 0, 0)] * 8 for _ in range(6)]
        for y in (2, 3):
            for x in (4, 5):
                frame[y][x] = (240, 20, 20)
        detection = detect_color_shape(frame, min_area=3)
        self.assertEqual(detection["status"], "detected")
        self.assertAlmostEqual(detection["image_x"], 4.5)
        self.assertAlmostEqual(detection["image_y"], 2.5)
        self.assertEqual(detection["area"], 4)
        self.assertEqual(ColorShapeDetector(min_area=3).detect(frame)["status"], "detected")

    def test_stdlib_color_detector_records_miss(self):
        frame = [[(0, 0, 0)] * 3 for _ in range(3)]
        detection = detect_color_shape(frame)
        self.assertEqual(detection["status"], "not_detected")
        self.assertEqual(detection["confidence"], 0.0)
        self.assertIsNone(detection["image_x"])

    def test_process_points_outputs_heading_speed_segments_and_anomalies(self):
        points = [
            {"frame_index": 0, "time": 0.0, "image_x": 0, "image_y": 0, "confidence": 1},
            {"frame_index": 1, "time": 0.5, "image_x": 1, "image_y": 0, "confidence": 1},
            {"frame_index": 2, "time": 0.25, "image_x": 2, "image_y": 0, "confidence": 0.1},
            {"frame_index": 3, "time": 2.0, "image_x": None, "image_y": None, "confidence": 0},
        ]
        result = process_points(
            points,
            min_confidence=0.35,
            max_speed=1.5,
            max_time_gap=1.0,
            segment_classifier=lambda row: "straight" if row["world_x"] is not None else "unknown",
        )
        self.assertEqual(len(result.rows), 4)
        self.assertAlmostEqual(result.rows[0]["heading"], 0.0)
        self.assertAlmostEqual(result.rows[1]["velocity_estimate"], 2.0)
        self.assertEqual(result.rows[1]["segment"], "straight")
        anomaly_types = {item["type"] for item in result.anomalies}
        self.assertIn("large_jump", anomaly_types)
        self.assertIn("non_monotonic_time", anomaly_types)
        self.assertIn("low_confidence", anomaly_types)
        self.assertIn("missing_coordinates", anomaly_types)
        self.assertIn("detection_failure", anomaly_types)

    def test_load_json_csv_and_write_json_csv(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            json_path = root / "clicks.json"
            csv_path = root / "clicks.csv"
            json_path.write_text(
                json.dumps(
                    {
                        "points": [
                            {"time_ms": 0, "x": 1, "y": 2},
                            {"time_ms": 100, "x": 2, "y": 2},
                        ]
                    }
                ),
                encoding="utf-8",
            )
            with csv_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["time", "image_x", "image_y"])
                writer.writeheader()
                writer.writerow({"time": "0", "image_x": "1", "image_y": "2"})
            self.assertEqual(load_manual_points(json_path)[0]["time_ms"], 0)
            self.assertEqual(load_manual_points(csv_path)[0]["image_x"], "1")
            result = process_points(load_manual_points(json_path))
            self.assertIsInstance(result, TrajectoryResult)
            json_output = root / "trajectory.json"
            csv_output = root / "trajectory.csv"
            self.assertEqual(list(write_result(json_output, result)), ["result"])
            paths = write_result(csv_output, result)
            self.assertEqual(set(paths), {"trajectory", "anomalies"})
            self.assertTrue(json_output.exists())
            self.assertTrue(csv_output.exists())
            self.assertTrue(Path(paths["anomalies"]).exists())
            saved = json.loads(json_output.read_text(encoding="utf-8"))
            self.assertEqual(saved["samples"], 2)
            self.assertEqual(len(saved["trajectory"]), 2)

    def test_probe_video_reports_missing_file(self):
        result = probe_video("/tmp/definitely-not-a-smart-car-video.mp4")
        self.assertFalse(result["available"])
        self.assertIn("error", result)
        self.assertIn("path", result)


if __name__ == "__main__":
    unittest.main()
