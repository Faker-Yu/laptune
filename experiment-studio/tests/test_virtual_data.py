import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.schemas import validate_run
from smart_car_studio.virtual_data import (
    FaultConfig, VirtualExperimentConfig, case_definitions, evaluate_case,
    generate_case, generate_experiment, score_case,
)


class VirtualDataTests(unittest.TestCase):
    def test_complete_deterministic_run_and_separate_truth(self):
        with tempfile.TemporaryDirectory() as directory:
            config = VirtualExperimentConfig(seed=7, track_id="combined")
            first = generate_experiment(Path(directory) / "a", config)
            second = generate_experiment(Path(directory) / "b", config)
            expected = {
                "manifest.json", "vehicle-profile.json", "parameters.json", "firmware.json",
                "telemetry.csv", "vision.csv", "imu.csv", "trajectory.csv", "metrics.json",
                "ground-truth.json", "marker-ground-truth.csv", "marker-detections.csv",
                "overhead/calibration.json", "overhead/trajectory.csv",
            }
            self.assertEqual({str(path.relative_to(first)) for path in first.rglob("*") if path.is_file()}, expected)
            self.assertEqual((first / "telemetry.csv").read_bytes(), (second / "telemetry.csv").read_bytes())
            manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["ground_truth_separate"])
            self.assertEqual(manifest["parameter_version"], json.loads(
                (first / "parameters.json").read_text(encoding="utf-8")
            )["parameter_version"])
            self.assertEqual(manifest["parameter_version"], json.loads(
                (first / "firmware.json").read_text(encoding="utf-8")
            )["parameter_version"])
            self.assertNotIn("ground_truth", manifest["artifacts"])
            self.assertTrue(all("sha256" in item and "rows" in item and "units" in item
                                for item in manifest["artifacts"].values()))
            detections = (first / "marker-detections.csv").read_text(encoding="utf-8")
            self.assertNotIn("ground_truth_", detections)
            self.assertIn("marker_id", detections.splitlines()[0])
            self.assertIn(",23,", detections)
            self.assertTrue(validate_run(first)["valid"])

    def test_fault_injection_is_visible_and_seeded(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate_experiment(
                Path(directory) / "run",
                VirtualExperimentConfig(
                    seed=2, fault=FaultConfig(vision_dropout_probability=1.0, saturation_after_s=0.0)
                ),
            )
            vision = (root / "vision.csv").read_text(encoding="utf-8")
            telemetry = (root / "telemetry.csv").read_text(encoding="utf-8")
            self.assertIn("false", vision)
            rows = list(csv.DictReader(telemetry.splitlines()))
            self.assertTrue(all(row["fault_active"] == "true" for row in rows))
            self.assertIn("saturated", rows[0])

    def test_motor_response_no_stepwise_alternation_and_physical_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate_experiment(
                Path(directory) / "run",
                VirtualExperimentConfig(track_id="straight", duration_s=2.0,
                                        parameters={"vehicle": {"max_motor_mps": 0.6}}),
            )
            with (root / "telemetry.csv").open(encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            wheels = [float(row["left_wheel_speed"]) for row in rows]
            self.assertTrue(all(0 <= speed <= 0.6 for speed in wheels))
            self.assertTrue(all(right >= left for left, right in zip(wheels, wheels[1:5])))
            self.assertTrue(any(row["saturated"] == "true" for row in rows))

    def test_catalog_separates_truth_and_preserves_existing_case(self):
        cases = case_definitions()
        self.assertGreaterEqual(len(cases), 20)
        self.assertEqual(len({case.case_id for case in cases}), len(cases))
        self.assertTrue(all("straight" not in case.case_id and "fault" not in case.case_id for case in cases))
        with tempfile.TemporaryDirectory() as directory:
            public, private = generate_case(directory, cases[0].case_id)
            self.assertFalse((public / "ground-truth.json").exists())
            self.assertTrue((private / "ground-truth.json").exists())
            self.assertTrue(evaluate_case(public)["quality_valid"])
            self.assertEqual(score_case(public, private)["scope"], "post_hoc_synthetic_truth_scoring_only")
            with self.assertRaises(FileExistsError):
                generate_case(directory, cases[0].case_id)
            for case in cases[1:]:
                public, private = generate_case(directory, case.case_id)
                self.assertTrue(public.exists() and private.exists())

    def test_all_tracks_and_parameter_change_affect_closed_loop_trajectory(self):
        with tempfile.TemporaryDirectory() as directory:
            roots = [
                generate_experiment(Path(directory) / track, VirtualExperimentConfig(track_id=track, seed=3))
                for track in ("straight", "ellipse", "s-bend", "tight", "combined")
            ]
            self.assertEqual(len(roots), 5)
            baseline = generate_experiment(Path(directory) / "base", VirtualExperimentConfig(seed=8))
            changed = generate_experiment(
                Path(directory) / "changed",
                VirtualExperimentConfig(seed=8, parameters={"steering": {"kp": 0.2, "kd": 0.0}}),
            )
            self.assertNotEqual(
                (baseline / "overhead/trajectory.csv").read_bytes(),
                (changed / "overhead/trajectory.csv").read_bytes(),
            )

    def test_default_marker_geometry_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate_experiment(Path(directory) / "run")
            rows = (root / "marker-ground-truth.csv").read_text(encoding="utf-8")
            self.assertIn("marker_id,side_m", rows)
            self.assertIn("23,0.1", rows)
            with self.assertRaises(FileExistsError):
                generate_experiment(root)


if __name__ == "__main__":
    unittest.main()
