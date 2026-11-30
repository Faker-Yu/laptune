import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]


class CliTests(unittest.TestCase):
    def run_cli(self, *arguments):
        return subprocess.run(
            [sys.executable, "-m", "smart_car_studio.cli", *arguments],
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )

    def test_required_commands_are_discoverable(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        for command in (
            "generate", "validate", "marker-track", "metrics", "analyze",
            "orchestrate", "optimize", "sandbox-replay", "compare",
            "run-offline-e2e", "cases", "export-report",
            "codex-handoff", "codex-record", "codex-failed", "codex-summary",
            "codex-optimize",
        ):
            with self.subTest(command=command):
                self.assertIn(command, result.stdout)
                help_result = self.run_cli(command, "--help")
                self.assertEqual(help_result.returncode, 0, help_result.stderr)

    def test_local_workflow_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run-0001"
            shutil.copytree(ROOT / "examples" / "run-0001", run)
            commands = (
                "validate", "metrics", "analyze", "orchestrate", "optimize",
                "sandbox-replay", "run-offline-e2e", "export-report",
            )
            for command in commands:
                with self.subTest(command=command):
                    result = self.run_cli(command, str(run))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    payload = json.loads(result.stdout)
                    self.assertTrue(payload["offline_only"])
                    self.assertFalse(payload["real_vehicle_action_allowed"])
                    self.assertEqual(payload["network_access"], "disabled")
                    self.assertTrue(payload["human_review_required"])
            generated = Path(directory) / "generated-run"
            result = self.run_cli("generate", str(generated))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((generated / "manifest.json").exists())
            result = self.run_cli("compare", str(run), str(run))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["round_count"], 2)

    def test_optimize_bootstraps_missing_offline_pipeline(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run-0001"
            shutil.copytree(ROOT / "examples" / "run-0001", run)
            result = self.run_cli("optimize", str(run))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((run / "offline-pipeline.json").exists())

    def test_orchestrate_keeps_legacy_next_experiment_field(self):
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "run-0001"
            shutil.copytree(ROOT / "examples" / "run-0001", run)
            result = self.run_cli("orchestrate", str(run))
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["record_type"], "AgentSession")
            self.assertIsInstance(payload["next_experiment"], dict)


if __name__ == "__main__":
    unittest.main()
