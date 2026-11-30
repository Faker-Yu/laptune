from __future__ import annotations

import csv
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.schemas import (  # noqa: E402
    QUALITY_STATUSES,
    QualityStatus,
    validate_marker_detection_quality,
    validate_marker_quality,
    validate_run,
    validate_time_axis,
    validate_version_consistency,
)


class SchemaQualityTests(unittest.TestCase):
    def test_quality_statuses_and_marker_gate(self):
        self.assertEqual(QualityStatus.BLOCKED.value, "blocked")
        self.assertEqual(QUALITY_STATUSES, {
            "complete", "partial", "low_confidence", "invalid", "blocked"
        })
        result = validate_marker_quality([
            {"detection_status": "detected", "confidence": 0.9},
            {"detection_status": "lost", "confidence": 0.1},
        ], min_detection_ratio=0.8)
        self.assertFalse(result["valid"])
        self.assertTrue(result["block_optimizer"])
        self.assertEqual(validate_marker_detection_quality, validate_marker_quality)
        for confidence in (None, "", "nan", -0.1, 1.1):
            result = validate_marker_quality([
                {"detection_status": "detected", "confidence": confidence},
            ], min_detection_ratio=0.0)
            self.assertTrue(result["block_optimizer"])

    def test_time_axis_reports_duplicates_and_period(self):
        result = validate_time_axis(
            [{"time": 0.0}, {"time": 0.1}, {"time": 0.1}],
            "telemetry",
            expected_period_s=0.1,
        )
        self.assertTrue(any("重复" in error for error in result["errors"]))
        self.assertEqual(result["interval_mean_s"], 0.1)

    def test_artifact_metadata_hash_size_rows_and_version_are_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            csv_path = root / "telemetry.csv"
            csv_path.write_text("time,speed\n0,1\n0.1,1\n", encoding="utf-8")
            digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()
            manifest = {
                "schema_version": "smart-car-offline/v1",
                "run_id": "quality",
                "timestamp": "2026-10-14T00:00:00Z",
                "firmware_version": "offline",
                "parameter_version": "p1",
                "vehicle_profile_version": "v1",
                "track_id": "t",
                "scenario_id": "s",
                "data_quality": {"status": "complete"},
                "stop_reason": "completed",
                "artifacts": {
                    "telemetry": {
                        "path": "telemetry.csv",
                        "sha256": digest,
                        "size_bytes": csv_path.stat().st_size,
                        "rows": 2,
                        "source": "simulation",
                        "units": {"time": "s"},
                        "rate": {"nominal_period_s": 0.1},
                        "time_axis": "time",
                        "coverage": 1.0,
                        "missing_semantics": ["missing"],
                    },
                    "vision": None,
                    "imu": None,
                    "overhead": None,
                },
            }
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            result = validate_run(root)
            self.assertTrue(result["valid"], result["errors"])
            self.assertTrue(result["optimizer_gate"]["block_optimizer"])
            self.assertTrue(any("新协议缺少" in item for item in result["optimizer_gate"]["reasons"]))
            csv_path.write_text("time,speed\n0,2\n", encoding="utf-8")
            result = validate_run(root)
            self.assertFalse(result["valid"])
            self.assertTrue(result["optimizer_gate"]["block_optimizer"])
            self.assertTrue(any("sha256" in item for item in result["errors"]))

    def test_quality_statuses_and_legacy_gate(self):
        fixture = ROOT / "examples" / "run-0001"
        manifest = json.loads((fixture / "manifest.json").read_text(encoding="utf-8"))
        manifest["data_quality"] = {"status": "partial"}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            for name in ("telemetry.csv", "vision.csv"):
                (root / name).write_bytes((fixture / name).read_bytes())
            result = validate_run(root)
            self.assertTrue(result["optimizer_gate"]["block_optimizer"])
            self.assertEqual(result["optimizer_gate"]["status"], "blocked")

    def test_artifact_path_and_hidden_label_are_rejected_or_scrubbed(self):
        manifest = {
            "run_id": "r", "timestamp": "t", "firmware_version": "f",
            "parameter_version": "p", "vehicle_profile_version": "v",
            "track_id": "t", "scenario_id": "s",
            "data_quality": {}, "stop_reason": "completed",
            "artifacts": {"x": "../secret.csv", "ground_truth": "ground-truth.json"},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            result = validate_run(root)
            self.assertTrue(any("隐藏真值" in item for item in result["errors"]))
            self.assertNotIn("ground_truth", result["manifest"].get("artifacts", {}))

    def test_version_consistency_is_a_blocking_validation(self):
        errors = validate_version_consistency(
            {
                "schema_version": "smart-car-offline/v1",
                "run_id": "r1",
                "parameter_version": "p1",
                "vehicle_profile_version": "v1",
                "firmware_version": "f1",
            },
            parameters={"run_id": "r1", "parameter_version": "p2"},
        )
        self.assertTrue(any("parameter_version" in item for item in errors))

    def test_legacy_fixture_remains_valid_but_exposes_quality_contract(self):
        fixture = ROOT / "examples" / "run-0001"
        result = validate_run(fixture)
        self.assertTrue(result["valid"], result["errors"])
        self.assertIn("optimizer_gate", result)
        self.assertIn("quality", result)


if __name__ == "__main__":
    unittest.main()
