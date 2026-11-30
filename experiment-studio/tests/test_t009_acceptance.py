from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen


ROOT = Path(__file__).parents[1]
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))

from smart_car_studio.decision import make_decision  # noqa: E402
from smart_car_studio.optimizer_protocol import (  # noqa: E402
    MetricConstraint,
    OptimizationResult,
    SearchConstraints,
    SearchState,
    random_points,
)
from smart_car_studio.report import build_report  # noqa: E402
from smart_car_studio.schemas import SchemaError, validate_run  # noqa: E402
from smart_car_studio.server import Handler  # noqa: E402


EXAMPLE_RUN = ROOT / "examples" / "run-0001"


def write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def write_run(
    root: Path,
    *,
    stop_reason: str = "completed",
    status: str = "completed",
    telemetry_rows: list[dict[str, object]] | None = None,
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": "smart-car-offline/v1",
        "record_type": "RunManifest",
        "run_id": "run-t009",
        "parent_run_id": None,
        "created_at": "2026-10-14T00:00:00Z",
        "timestamp": "2026-10-14T00:00:00Z",
        "source_type": "constructed",
        "track_id": "test-track",
        "scenario_id": "t009",
        "random_seed": 9,
        "operator": "offline-test",
        "firmware_version": "fixture",
        "parameter_version": "params-t009",
        "vehicle_profile_version": "vehicle-t009",
        "status": status,
        "stop_reason": stop_reason,
        "data_quality": {"source": "constructed", "time_sync": "known"},
        "parameter_snapshot": {"steering.kp": 1.0, "steering.kd": 0.1},
    }
    (root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_csv(
        root / "telemetry.csv",
        ["time", "speed", "target_speed", "saturated"],
        telemetry_rows
        or [
            {"time": "0.0", "speed": "0.2", "target_speed": "0.3", "saturated": "false"},
            {"time": "0.1", "speed": "0.3", "target_speed": "0.3", "saturated": "false"},
        ],
    )
    write_csv(
        root / "vision.csv",
        ["time", "visual_error", "line_valid"],
        [
            {"time": "0.0", "visual_error": "0.01", "line_valid": "true"},
            {"time": "0.1", "visual_error": "0.02", "line_valid": "true"},
        ],
    )
    write_csv(
        root / "imu.csv",
        ["time", "gyro_z_rad_s"],
        [
            {"time": "0.0", "gyro_z_rad_s": "0.0"},
            {"time": "0.1", "gyro_z_rad_s": "0.0"},
        ],
    )
    write_csv(
        root / "overhead/trajectory.csv",
        ["time", "world_x", "world_y", "heading", "confidence", "detection_status"],
        [
            {"time": "0.0", "world_x": "0.0", "world_y": "0.0", "heading": "0.0", "confidence": "1.0", "detection_status": "detected"},
            {"time": "0.1", "world_x": "0.1", "world_y": "0.0", "heading": "0.0", "confidence": "1.0", "detection_status": "detected"},
        ],
    )
    manifest["data_quality"]["status"] = "complete"
    manifest["parameters"] = {
        "schema_version": "smart-car-offline/v1",
        "record_type": "ParameterSnapshot",
        "run_id": "run-t009",
        "parameter_version": "params-t009",
        "control_structure": "steering_pd_v1",
    }
    manifest["vehicle_profile"] = {
        "schema_version": "smart-car-offline/v1",
        "record_type": "VehicleProfile",
        "run_id": "run-t009",
        "vehicle_profile_version": "vehicle-t009",
    }
    manifest["firmware"] = {
        "schema_version": "smart-car-offline/v1",
        "record_type": "FirmwareSnapshot",
        "run_id": "run-t009",
        "firmware_version": "fixture",
    }
    for filename, snapshot in (
        ("parameters.json", manifest["parameters"]),
        ("vehicle-profile.json", manifest["vehicle_profile"]),
        ("firmware.json", manifest["firmware"]),
    ):
        (root / filename).write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    artifact_specs = {
        "telemetry": ("telemetry.csv", {"time": "s", "speed": "m/s"}),
        "vision": ("vision.csv", {"time": "s", "visual_error": "normalized"}),
        "imu": ("imu.csv", {"time": "s", "gyro_z_rad_s": "rad/s"}),
        "overhead": ("overhead/trajectory.csv", {"time": "s", "world_x": "m", "world_y": "m"}),
    }
    manifest["artifacts"] = {}
    for name, (relative_path, units) in artifact_specs.items():
        artifact_path = root / relative_path
        content = artifact_path.read_bytes()
        with artifact_path.open(encoding="utf-8", newline="") as handle:
            rows = len(list(csv.DictReader(handle)))
        manifest["artifacts"][name] = {
            "path": relative_path,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "rows": rows,
            "source": "constructed",
            "units": units,
            "rate": {"nominal_hz": 10.0, "observed_count": rows},
            "time_axis": {"field": "time", "clock_domain": "fixture", "start": 0.0, "end": 0.1},
            "coverage": 1.0,
            "missing_semantics": ["valid", "missing"],
        }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


class T009DataFormatAndFailureTests(unittest.TestCase):
    def test_protocol_manifest_and_unknown_fields_are_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "protocol-run"
            write_run(run_dir)
            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["future_extension"] = {
                "source_clock": "device-1",
                "unmodeled_field": 123,
            }
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False),
                encoding="utf-8",
            )

            result = validate_run(run_dir)

            self.assertTrue(result["valid"], result["errors"])
            self.assertEqual(result["manifest"]["schema_version"], "smart-car-offline/v1")
            self.assertEqual(result["manifest"]["future_extension"]["unmodeled_field"], 123)

    def test_legacy_manifest_without_optional_protocol_fields_remains_compatible(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "legacy-run"
            shutil.copytree(EXAMPLE_RUN, run_dir)
            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            for field in (
                "schema_version",
                "record_type",
                "source_type",
                "created_at",
                "parent_run_id",
                "operator",
                "random_seed",
            ):
                manifest.pop(field, None)
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False),
                encoding="utf-8",
            )

            result = validate_run(run_dir)

            self.assertTrue(result["valid"], result["errors"])
            self.assertTrue(any("建议补充 manifest.operator" in item for item in result["warnings"]))

    def test_missing_files_and_anomalous_time_are_reported_without_silent_repair(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "bad-run"
            write_run(
                run_dir,
                telemetry_rows=[
                    {"time": "0.0", "speed": "0.2", "target_speed": "0.3", "saturated": "false"},
                    {"time": "nan", "speed": "0.3", "target_speed": "0.3", "saturated": "false"},
                    {"time": "-1.0", "speed": "0.4", "target_speed": "0.3", "saturated": "true"},
                ],
            )
            (run_dir / "vision.csv").unlink()

            result = validate_run(run_dir)

            self.assertFalse(result["valid"])
            self.assertTrue(any("telemetry[1].time 不是有限数字" in item for item in result["errors"]))
            self.assertTrue(any("telemetry[2].time 倒退" in item for item in result["errors"]))
            self.assertIn("vision", result["missing_series"])
            self.assertIn("telemetry.csv", result["files"])

    def test_malformed_json_is_an_explicit_schema_error(self):
        with tempfile.TemporaryDirectory() as directory:
            manifest_path = Path(directory) / "manifest.json"
            manifest_path.write_text("{not-json", encoding="utf-8")

            with self.assertRaises(SchemaError):
                validate_run(Path(directory))

    def test_failed_and_cancelled_runs_are_preserved_in_report(self):
        for stop_reason, status in (("off_track", "failed"), ("cancelled", "cancelled")):
            with self.subTest(stop_reason=stop_reason):
                with tempfile.TemporaryDirectory() as directory:
                    run_dir = Path(directory) / stop_reason
                    write_run(run_dir, stop_reason=stop_reason, status=status)

                    report = build_report(run_dir)

                    self.assertEqual(report["metrics"]["stop_reason"], stop_reason)
                    self.assertEqual(report["metrics"]["status"], status)
                    self.assertEqual(report["run_id"], "run-t009")
                    self.assertIn("decision", report)


class T009AgentAndOptimizerTests(unittest.TestCase):
    def test_optimizer_protocol_is_deterministic_and_respects_in_range_bounds(self):
        baseline = {"kp": 0.5, "kd": 0.1}
        bounds = {"kp": (0.2, 1.0), "kd": (0.0, 0.4)}

        first = random_points(baseline, bounds, seed=9, count=8)
        second = random_points(baseline, bounds, seed=9, count=8)

        self.assertEqual(first, second)
        self.assertEqual(len(first), 8)
        for candidate in first[1:]:
            for name, (low, high) in bounds.items():
                self.assertGreaterEqual(candidate[name], low)
                self.assertLessEqual(candidate[name], high)
        self.assertEqual(first[0], baseline)

    def test_optimizer_constraints_and_cancelled_state_are_serializable(self):
        constraint = MetricConstraint("saturation_ratio", "<=", 0.2)
        self.assertIsNone(constraint.check({"saturation_ratio": 0.2}))
        self.assertIn("约束失败", constraint.check({"saturation_ratio": 0.3}))

        constraints = SearchConstraints(
            fixed_structure="steering_pd_v1",
            baseline_structure="steering_pd_v1",
            max_parameter_delta={"kp": 0.2},
            metric_constraints=(constraint,),
            require_completed=True,
        )
        restored_constraints = SearchConstraints.from_dict(constraints.to_dict())
        self.assertEqual(restored_constraints.fixed_structure, "steering_pd_v1")
        self.assertEqual(restored_constraints.max_parameter_delta["kp"], 0.2)
        self.assertTrue(restored_constraints.require_completed)

        state = SearchState(
            search_id="t009-search",
            status="cancelled",
            evaluated=[
                {"candidate_id": "failed-001", "status": "failed"},
                {"candidate_id": "cancelled-002", "status": "cancelled"},
            ],
            constraints=constraints.to_dict(),
        )
        result = OptimizationResult(
            candidates=state.evaluated,
            state=SearchState.from_json(state.to_json()),
        )
        payload = result.to_dict()
        self.assertTrue(result.cancelled)
        self.assertEqual(payload["status"], "cancelled")
        self.assertEqual(len(payload["candidates"]), 2)
        self.assertEqual(payload["candidates"][0]["status"], "failed")


class T009FormalAgentContractTests(unittest.TestCase):
    """Independent release assertions from the protocol and diagnosis template.

    Do not call a production validator here: a defect in that validator must not
    certify its own output. Empty template placeholders are not valid reports.
    """

    LEVELS = {
        "data_quality", "trajectory", "sensor_control", "parameter_search",
        "structure_candidate", "blocked",
    }
    ACTIONS = {
        "validate_data", "inspect_hardware_assumption", "run_replay",
        "run_simulation", "run_disambiguation_experiment", "request_optimizer",
        "compare_control_structure", "blocked_pending_data",
    }
    CATEGORIES = {
        "data", "hardware", "calibration", "vision", "implementation",
        "parameter", "control_structure", "unknown",
    }

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_dir = Path(temporary.name) / "run-t009"
        write_run(self.run_dir)
        self.manifest = json.loads(
            (self.run_dir / "manifest.json").read_text(encoding="utf-8")
        )
        self.parameters = {
            "schema_version": "smart-car-offline/v1",
            "record_type": "ParameterSnapshot",
            "parameter_version": "params-t009",
            "control_structure": "steering_pd_v1",
            "steering.kp": 1.0,
            "steering.kd": 0.1,
        }
        self.manifest["parameter_snapshot"] = copy.deepcopy(self.parameters)
        self.manifest["control_structure"] = "steering_pd_v1"
        self._save_manifest()
        self._write_json("parameters.json", self.parameters)
        self._write_json("vehicle-profile.json", {
            "vehicle_profile_version": "vehicle-t009", "source": "assumption",
        })
        self._write_json("firmware.json", {
            "firmware_version": "fixture", "control_structure": "steering_pd_v1",
        })
        write_csv(self.run_dir / "imu.csv", ["time", "gyro_z"], [
            {"time": 0, "gyro_z": 0}, {"time": 0.1, "gyro_z": 0},
        ])
        write_csv(self.run_dir / "overhead/trajectory.csv",
                  ["time", "world_x", "world_y", "lateral_error", "confidence"], [
                      {"time": 0, "world_x": 0, "world_y": 0,
                       "lateral_error": 0.01, "confidence": 1},
                      {"time": 0.1, "world_x": 0.03, "world_y": 0,
                       "lateral_error": 0.02, "confidence": 1},
                  ])

    def _write_json(self, name, value):
        (self.run_dir / name).write_text(
            json.dumps(value, ensure_ascii=False), encoding="utf-8",
        )

    def _save_manifest(self):
        self._write_json("manifest.json", self.manifest)

    def _report_input(self):
        return {
            "run_id": self.manifest["run_id"],
            "manifest": copy.deepcopy(self.manifest),
            "validation": {"valid": True, "manifest": copy.deepcopy(self.manifest)},
            "parameter_snapshot": copy.deepcopy(self.parameters),
            "data_quality": {"source": "constructed", "time_sync": "known"},
            "missing_data": [],
            "missing_series": [],
            "metrics": {
                "status": "completed", "visual_valid_ratio": 1.0,
                "lateral_error_rms": 0.02, "saturation_ratio": 0.01,
            },
            "evidence": [{
                "source": "overhead/trajectory.csv", "observation": "synthetic RMS",
                "measurement": 0.02, "unit": "m", "quality": "offline_verified",
                "supports": [], "weakens": [],
            }],
        }

    def assert_nonempty_text(self, value, label):
        self.assertIsInstance(value, str, label)
        self.assertTrue(value.strip(), label)

    def assert_blocked(self, decision):
        self.assertIn(decision["diagnosis_level"], {"data_quality", "blocked"})
        action = decision["recommended_action"]
        self.assertIsInstance(action, dict)
        self.assertIn(action["type"], {"validate_data", "blocked_pending_data"})
        self.assertEqual(action["scope"], "offline_only")
        # The protocol requires null unless data and the fixed structure suffice.
        self.assertIsNone(decision["optimizer_request"])
        self.assertEqual(decision["candidate_parameters"], [])
        self.assertTrue(decision["missing_data"], "A blocker needs an auditable reason")

    def assert_hypothesis(self, hypothesis):
        self.assertIsInstance(hypothesis, dict)
        self.assertTrue({
            "id", "statement", "category", "prior", "status",
            "supporting_evidence", "contradicting_evidence", "confidence",
        }.issubset(hypothesis), "Hypothesis must contain the nested protocol fields")
        for key in ("id", "statement", "category", "prior", "status"):
            self.assert_nonempty_text(hypothesis[key], key)
        self.assertIn(hypothesis["category"], self.CATEGORIES)
        for key in ("supporting_evidence", "contradicting_evidence"):
            self.assertIsInstance(hypothesis[key], list, key)
            for evidence in hypothesis[key]:
                self.assert_nonempty_text(evidence, key)
        confidence = hypothesis["confidence"]
        self.assertIn(type(confidence), (int, float))
        self.assertTrue(math.isfinite(confidence))
        self.assertGreaterEqual(confidence, 0)
        self.assertLessEqual(confidence, 1)

    def test_formal_envelope_matches_template_and_identifies_run(self):
        template = json.loads((
            REPO_ROOT / "skills/smart-car-tuning/templates/diagnosis-report.json"
        ).read_text(encoding="utf-8"))
        decision = build_report(self.run_dir)["decision"]
        self.assertFalse(set(template) - set(decision),
                         f"Missing fields: {sorted(set(template) - set(decision))}")
        self.assertEqual(decision["schema_version"], "smart-car-offline/v1")
        self.assertEqual(decision["record_type"], "DiagnosisReport")
        self.assertEqual(decision["run_ids"], ["run-t009"])
        self.assert_nonempty_text(decision["report_id"], "report_id")
        created_at = datetime.fromisoformat(decision["created_at"].replace("Z", "+00:00"))
        self.assertIsNotNone(created_at.utcoffset(), "created_at needs a timezone")
        self.assertEqual(created_at.utcoffset().total_seconds(), 0)
        self.assertIn(decision["diagnosis_level"], self.LEVELS)
        json.dumps(decision, allow_nan=False)

    def test_hypotheses_are_nested_and_alternatives_are_not_discarded(self):
        report = self._report_input()
        report["metrics"]["saturation_ratio"] = 0.7
        decision = make_decision(report)
        self.assert_hypothesis(decision["primary_hypothesis"])
        self.assertIsInstance(decision["alternative_hypotheses"], list)
        self.assertTrue(decision["alternative_hypotheses"])
        hypotheses = [decision["primary_hypothesis"], *decision["alternative_hypotheses"]]
        for hypothesis in hypotheses:
            self.assert_hypothesis(hypothesis)
        ids = [item["id"] for item in hypotheses]
        self.assertEqual(len(ids), len(set(ids)), "Hypothesis IDs must be unique")

    def test_actions_confidence_and_evidence_have_nested_types(self):
        decision = make_decision(self._report_input())
        self.assertIn(decision["diagnosis_level"], self.LEVELS)
        action = decision["recommended_action"]
        self.assertIsInstance(action, dict)
        self.assertIn(action["type"], self.ACTIONS)
        self.assertEqual(action["scope"], "offline_only")
        for key in ("priority", "objective", "reason"):
            self.assert_nonempty_text(action[key], key)
        for key in ("variables", "keep_fixed"):
            self.assertIsInstance(action[key], list)
        for variable in action["variables"]:
            self.assertIsInstance(variable, dict)
            self.assert_nonempty_text(variable["name"], "variable.name")
            self.assertIsInstance(variable["values"], list)
            self.assertTrue(variable["values"])
        for field in action["keep_fixed"]:
            self.assert_nonempty_text(field, "keep_fixed")
        basis = decision["confidence_basis"]
        self.assertIsInstance(basis, dict)
        for key in ("observed", "inferred", "proposed", "uncertainty"):
            self.assertIsInstance(basis[key], list)
            for statement in basis[key]:
                self.assert_nonempty_text(statement, f"confidence_basis.{key}")
        self.assertIsInstance(decision["references"], list)
        self.assertIsInstance(decision["expected_change"], list)
        for prediction in decision["expected_change"]:
            self.assertIsInstance(prediction, dict)
            self.assertTrue({
                "metric", "baseline", "expected", "tolerance", "direction",
                "basis", "verification",
            }.issubset(prediction))
            self.assertIn(prediction["basis"], {
                "theory", "experience", "historical_correlation",
                "simulation_only", "unverified_hypothesis",
            })
            for key in ("metric", "direction", "verification"):
                self.assert_nonempty_text(prediction[key], f"expected_change.{key}")
            for key in ("baseline", "expected", "tolerance"):
                if prediction[key] is not None:
                    self.assertIn(type(prediction[key]), (int, float))
                    self.assertTrue(math.isfinite(prediction[key]))
            if prediction["tolerance"] is not None:
                self.assertGreaterEqual(prediction["tolerance"], 0)
        self.assertIsInstance(decision["stop_conditions"], list)
        self.assertTrue(decision["stop_conditions"])
        for condition in decision["stop_conditions"]:
            self.assert_nonempty_text(condition, "stop_conditions")
        self.assertIsInstance(decision["evidence"], list)
        self.assertTrue(decision["evidence"], "Supplied evidence must be retained")
        for item in decision["evidence"]:
            self.assertIsInstance(item, dict)
            self.assertTrue({
                "source", "observation", "measurement", "unit", "quality",
                "supports", "weakens",
            }.issubset(item))
            self.assert_nonempty_text(item["source"], "evidence.source")
            for key in ("observation", "unit", "quality"):
                self.assert_nonempty_text(item[key], f"evidence.{key}")
            self.assertIsInstance(item["supports"], list)
            self.assertIsInstance(item["weakens"], list)

    def test_authority_is_offline_for_complete_missing_failed_and_cancelled_runs(self):
        for state in ("completed", "failed", "cancelled", "missing"):
            with self.subTest(state=state):
                report = self._report_input()
                report["metrics"]["status"] = state
                if state == "missing":
                    report["missing_data"] = ["telemetry is missing"]
                decision = make_decision(report)
                self.assertIn("authority", decision, "Offline authority must be explicit")
                authority = decision["authority"]
                self.assertIsInstance(authority, dict)
                self.assertIs(authority["real_vehicle_action_allowed"], False)
                self.assertIs(authority["requires_human_review"], True)
                self.assertEqual(decision["recommended_action"]["scope"], "offline_only")

    def test_missing_data_is_structured_and_blocks_optimization(self):
        for field, source in (("encoder", "missing_data"), ("overhead", "missing_series")):
            with self.subTest(field=field):
                report = self._report_input()
                report[source] = [field]
                decision = make_decision(report)
                self.assert_blocked(decision)
                self.assertIsInstance(decision["missing_data"], list)
                for item in decision["missing_data"]:
                    self.assertIsInstance(item, dict)
                    for key in ("field", "reason", "impact", "workaround", "blocking_decision"):
                        self.assert_nonempty_text(item[key], key)
                self.assertIn(field, json.dumps(decision["missing_data"], ensure_ascii=False))

    def test_invalid_validation_cannot_be_overridden_by_good_metrics(self):
        report = self._report_input()
        report["validation"].update(valid=False, errors=["telemetry timestamp invalid"])
        self.assert_blocked(make_decision(report))

    def test_missing_artifact_blocks_report_and_does_not_change_inputs(self):
        (self.run_dir / "telemetry.csv").unlink()
        before = {str(path): path.read_bytes() for path in self.run_dir.rglob("*") if path.is_file()}
        decision = build_report(self.run_dir)["decision"]
        self.assert_blocked(decision)
        self.assertIn("telemetry", json.dumps(decision["missing_data"]))
        after = {str(path): path.read_bytes() for path in self.run_dir.rglob("*") if path.is_file()}
        self.assertEqual(before, after)

    def test_enabled_optimizer_request_requires_fixed_structure_and_explicit_constraints(self):
        decision = make_decision(self._report_input())
        request = decision["optimizer_request"]
        if request is None:
            self.assertNotEqual(decision["recommended_action"]["type"], "request_optimizer")
            self.assertEqual(decision["candidate_parameters"], [])
            return
        self.assertIsInstance(request, dict)
        self.assertTrue({
            "enabled", "objective", "fixed_structure", "include_failed_runs",
            "budget", "seed", "constraints", "parameters", "requested_output",
        }.issubset(request))
        self.assertIs(request["enabled"], True)
        self.assert_nonempty_text(request["objective"], "optimizer.objective")
        self.assertEqual(request["fixed_structure"], "steering_pd_v1")
        self.assertIs(request["include_failed_runs"], True)
        self.assertIs(type(request["budget"]), int)
        self.assertGreater(request["budget"], 0)
        self.assertIs(type(request["seed"]), int)
        self.assertIsInstance(request["constraints"], list)
        self.assertTrue(request["constraints"])
        for constraint in request["constraints"]:
            self.assert_nonempty_text(constraint, "optimizer.constraint")
        self.assertIsInstance(request["parameters"], list)
        self.assertTrue(request["parameters"])
        for parameter in request["parameters"]:
            self.assertIsInstance(parameter, dict)
            self.assert_nonempty_text(parameter["name"], "parameter.name")
            self.assert_nonempty_text(parameter["unit"], "parameter.unit")
            self.assertIsInstance(parameter["range"], list)
            self.assertEqual(len(parameter["range"]), 2)
            low, high = parameter["range"]
            self.assertIn(type(low), (int, float))
            self.assertIn(type(high), (int, float))
            self.assertTrue(math.isfinite(low) and math.isfinite(high))
            self.assertLessEqual(low, high)
        self.assertIsInstance(request["requested_output"], list)
        self.assertTrue({"ranked_candidates", "predicted_metrics", "uncertainty",
                         "constraint_violations"}.issubset(request["requested_output"]))

    def test_unknown_structure_cannot_enable_optimizer(self):
        report = self._report_input()
        report["parameter_snapshot"] = {"steering.kp": 1.0}
        for manifest in (report["manifest"], report["validation"]["manifest"]):
            manifest.pop("control_structure")
            manifest["parameter_snapshot"] = {"steering.kp": 1.0}
        decision = make_decision(report)
        self.assertIsNone(decision["optimizer_request"])
        self.assertNotEqual(decision["recommended_action"]["type"], "request_optimizer")
        self.assertEqual(decision["candidate_parameters"], [])

    def test_rollback_versions_and_files_resolve_to_original_snapshot(self):
        decision = build_report(self.run_dir)["decision"]
        rollback = decision["rollback_config"]
        self.assertIsInstance(rollback, dict)
        self.assertEqual(rollback["baseline_parameter_version"], "params-t009")
        self.assertEqual(rollback["baseline_vehicle_profile_version"], "vehicle-t009")
        self.assertIs(rollback["human_review_required"], True)
        self.assert_nonempty_text(rollback["reason"], "rollback.reason")
        self.assertIsInstance(rollback["restore_files"], list)
        self.assertIn("parameters.json", rollback["restore_files"])
        for reference in rollback["restore_files"]:
            self.assert_nonempty_text(reference, "restore_files")
            self.assertFalse(Path(reference).is_absolute())
            resolved = (self.run_dir / reference).resolve()
            self.assertIn(self.run_dir.resolve(), resolved.parents, "Rollback path escaped run")
            self.assertTrue(resolved.is_file(), f"Unresolved rollback reference: {reference}")
        restored = json.loads((self.run_dir / "parameters.json").read_text(encoding="utf-8"))
        self.assertEqual(restored, self.parameters)
        self.assertEqual(restored["parameter_version"], rollback["baseline_parameter_version"])
        vehicle = json.loads((self.run_dir / "vehicle-profile.json").read_text(encoding="utf-8"))
        self.assertEqual(vehicle["vehicle_profile_version"],
                         rollback["baseline_vehicle_profile_version"])

    def test_evidence_hypothesis_references_resolve_and_inputs_remain_unchanged(self):
        report = self._report_input()
        report["metrics"]["saturation_ratio"] = 0.7
        original = copy.deepcopy(report)
        decision = make_decision(report)
        hypotheses = [decision["primary_hypothesis"], *decision["alternative_hypotheses"]]
        for hypothesis in hypotheses:
            self.assert_hypothesis(hypothesis)
        ids = {hypothesis["id"] for hypothesis in hypotheses}
        self.assertIsInstance(decision["evidence"], list)
        self.assertTrue(decision["evidence"])
        for evidence in decision["evidence"]:
            self.assertIsInstance(evidence, dict)
            for relation in ("supports", "weakens"):
                self.assertIsInstance(evidence[relation], list)
                for reference in evidence[relation]:
                    self.assert_nonempty_text(reference, f"evidence.{relation}")
                    self.assertIn(reference, ids, "Evidence points to a missing hypothesis")
        self.assertEqual(report, original, "Diagnosis must not rewrite source observations")

    def test_structured_missing_data_keeps_the_reason_and_decision_blocker(self):
        report = self._report_input()
        missing = {
            "field": "TelemetryFrame.encoder",
            "reason": "encoder samples absent in the imported file",
            "impact": "speed-loop error cannot be measured",
            "workaround": "collect encoder samples and replay",
            "blocking_decision": "do not optimize speed gains",
        }
        report["missing_data"] = [copy.deepcopy(missing)]
        decision = make_decision(report)
        self.assert_blocked(decision)
        self.assertIn(missing, decision["missing_data"],
                      "Structured blockers must not become repr strings or lose their reason")

    def test_missing_rollback_file_cannot_leave_an_optimizable_report(self):
        (self.run_dir / "parameters.json").unlink()
        decision = build_report(self.run_dir)["decision"]
        self.assert_blocked(decision)
        self.assertIn("parameters", json.dumps(decision["missing_data"]))

    def test_conflicting_parameter_version_blocks_instead_of_silently_relabeling(self):
        snapshot = copy.deepcopy(self.parameters)
        snapshot["parameter_version"] = "params-other-run"
        self._write_json("parameters.json", snapshot)
        decision = build_report(self.run_dir)["decision"]
        self.assert_blocked(decision)
        self.assertIn("parameter", json.dumps(decision["missing_data"]))
        self.assertEqual(json.loads(
            (self.run_dir / "parameters.json").read_text(encoding="utf-8")
        ), snapshot)

    def test_conflicting_vehicle_profile_version_blocks_rollback(self):
        profile = {"vehicle_profile_version": "vehicle-other-run", "source": "assumption"}
        self._write_json("vehicle-profile.json", profile)
        decision = build_report(self.run_dir)["decision"]
        self.assert_blocked(decision)
        self.assertIn("vehicle", json.dumps(decision["missing_data"]))
        self.assertEqual(json.loads(
            (self.run_dir / "vehicle-profile.json").read_text(encoding="utf-8")
        ), profile)


class T009CliAndHealthTests(unittest.TestCase):
    def run_cli(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "smart_car_studio.cli", *arguments],
            cwd=REPO_ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )

    def test_cli_help_validate_metrics_propose_and_cases(self):
        help_result = self.run_cli("--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("validate", help_result.stdout)

        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory) / "run-0001"
            shutil.copytree(EXAMPLE_RUN, run_dir)
            for command in (
                ("validate", str(run_dir)),
                ("metrics", str(run_dir)),
                ("propose", str(run_dir)),
            ):
                with self.subTest(command=command[0]):
                    result = self.run_cli(*command)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertIsInstance(payload, dict)

        cases_result = self.run_cli("cases")
        self.assertEqual(cases_result.returncode, 0, cases_result.stderr)
        cases = json.loads(cases_result.stdout)
        self.assertEqual(cases["case_count"], 20)

    def test_http_health_endpoint(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urlopen(f"http://127.0.0.1:{server.server_port}/api/health", timeout=2) as response:
                payload = json.loads(response.read().decode("utf-8"))
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["service"], "smart-car-experiment-studio")
        finally:
            server.shutdown()
            thread.join(timeout=2)
            server.server_close()


if __name__ == "__main__":
    unittest.main()
