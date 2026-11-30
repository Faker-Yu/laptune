from __future__ import annotations

import json
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).parents[1]))
from smart_car_studio.sandbox_adapter import SandboxAdapterError, run_comparison  # noqa: E402


class SandboxAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "active-comparison.mjs").touch()
        self.output = self.root / "qa-artifacts" / "comparison.json"

    def tearDown(self):
        self.temp.cleanup()

    def _valid_report(self):
        baseline = {
            "track": "oval", "seed": 42, "lab": "track",
            "speed": {"kp": 1.2}, "steering": {"kp": 1.2},
            "vehicle": {"servoDelayMs": 0},
            "camera": {"latencyMs": 0},
            "bridge": {"mode": "educational", "disturbances": {
                "vehicle": {"gripScale": 1},
                "sensor": {"camera": {"pixelNoise": 0}},
            }},
        }
        runs = []
        for name, patch_value in [
            ("baseline", {}),
            ("actuator_delay", {"vehicle": {"servoDelayMs": 60}}),
            ("low_grip", {"bridge": {"disturbances": {"vehicle": {"gripScale": 0.7}}}}),
            ("camera_disturbance", {"camera": {"latencyMs": 60}, "bridge": {
                "disturbances": {"sensor": {"camera": {"pixelNoise": 8}}}}}),
        ]:
            config = copy.deepcopy(baseline)
            if name == "actuator_delay":
                config["vehicle"]["servoDelayMs"] = 60
            elif name == "low_grip":
                config["bridge"]["disturbances"]["vehicle"]["gripScale"] = 0.7
            elif name == "camera_disturbance":
                config["camera"]["latencyMs"] = 60
                config["bridge"]["disturbances"]["sensor"]["camera"]["pixelNoise"] = 8
            runs.append({"scenario": name, "patch": patch_value, "run": {
                "status": "completed", "config": config,
                "metrics": {"rmsError": 0.01}, "samples": [{"time": 0.01}],
            }})
        report = {
            "basis": "simulation_only", "real_vehicle_validation": False,
            "pid_mapping_allowed": False,
            "runs": runs,
        }
        return report

    def test_invocation_persists_full_audit_without_pid_input(self):
        report = self._valid_report()
        with patch("smart_car_studio.sandbox_adapter.subprocess.run") as invoke:
            invoke.return_value.stdout = json.dumps(report)
            actual = run_comparison(self.output, sandbox_root=self.root, node_executable="node")
            self.assertEqual(actual["runs"], report["runs"])
            self.assertEqual(actual["comparison"][0]["metric_delta"]["rmsError"], 0)
        args = invoke.call_args.args[0]
        request = json.loads(args[2])
        self.assertEqual(request, {"track": "oval", "seed": 42, "servoDelayMs": 60,
                                   "gripScale": 0.7, "cameraLatencyMs": 60,
                                   "cameraPixelNoise": 8})
        self.assertEqual(invoke.call_args.kwargs["cwd"], self.root.resolve())
        self.assertEqual(json.loads(self.output.read_text()), actual)
        self.assertEqual(list(self.output.parent.glob(".sandbox-*")), [])

    def test_rejects_outside_output_and_invalid_perturbation_before_invocation(self):
        with patch("smart_car_studio.sandbox_adapter.subprocess.run") as invoke:
            with self.assertRaises(ValueError):
                run_comparison(self.root.parent / "escape.json", sandbox_root=self.root)
            with self.assertRaises(ValueError):
                run_comparison(self.output, sandbox_root=self.root, grip_scale=0)
            with self.assertRaises(TypeError):
                run_comparison(self.output, sandbox_root=self.root, left_pid={"kp": 1})
            invoke.assert_not_called()

    def test_bad_browser_result_does_not_replace_existing_audit(self):
        self.output.parent.mkdir()
        self.output.write_text('{"old":true}', encoding="utf-8")
        with patch("smart_car_studio.sandbox_adapter.subprocess.run") as invoke:
            invoke.return_value.stdout = json.dumps({
                "basis": "simulation_only", "real_vehicle_validation": False,
                "pid_mapping_allowed": False, "runs": [],
            })
            with self.assertRaises(FileExistsError):
                run_comparison(self.output, sandbox_root=self.root, node_executable="node")
        self.assertEqual(self.output.read_text(encoding="utf-8"), '{"old":true}')

    def test_invalid_result_is_not_archived(self):
        with patch("smart_car_studio.sandbox_adapter.subprocess.run") as invoke:
            invoke.return_value.stdout = json.dumps({
                "basis": "simulation_only", "real_vehicle_validation": False,
                "pid_mapping_allowed": False, "runs": [],
            })
            with self.assertRaises(SandboxAdapterError):
                run_comparison(self.output, sandbox_root=self.root, node_executable="node")
        self.assertFalse(self.output.exists())

    def test_rejects_pid_drift_and_unexpected_perturbation(self):
        for field in ("speed", "vehicle"):
            with self.subTest(field=field):
                report = self._valid_report()
                if field == "speed":
                    report["runs"][1]["run"]["config"]["speed"]["kp"] = 9
                else:
                    report["runs"][1]["run"]["config"]["vehicle"]["servoDelayMs"] = 90
                with patch("smart_car_studio.sandbox_adapter.subprocess.run") as invoke:
                    invoke.return_value.stdout = json.dumps(report)
                    with self.assertRaisesRegex(SandboxAdapterError, "配置或 PID 差异"):
                        run_comparison(self.output, sandbox_root=self.root,
                                       node_executable="node")
                self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
