from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.offline_pipeline import (  # noqa: E402
    load_pipeline_result,
    run_offline_history,
    run_offline_pipeline,
)


class OfflinePipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name) / "run"
        shutil.copytree(ROOT / "examples" / "run-0001", self.root)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_full_offline_pipeline_persists_audited_artifacts(self):
        result = run_offline_pipeline(self.root)
        self.assertEqual(result["result_status"], "offline_plan_ready")
        self.assertTrue(result["audit"]["passed"])
        self.assertFalse(result["audit"]["ground_truth_used"])
        self.assertEqual(result["decision"]["optimizer_request"], None)
        self.assertEqual(
            result["decision"]["recommended_action"]["type"],
            "blocked_pending_data",
        )
        for name in (
            "metrics.json",
            "agent-session.json",
            "analysis-report.json",
            "offline-pipeline.json",
        ):
            self.assertTrue((self.root / name).exists(), name)
        self.assertFalse((self.root / "optimizer-result.json").exists())
        saved = load_pipeline_result(self.root)
        self.assertEqual(saved["record_type"], "OfflinePipelineResult")
        self.assertTrue(saved["authority"]["offline_only"])

    def test_history_keeps_failed_or_blocked_rounds(self):
        second = self.root.parent / "run-2"
        shutil.copytree(self.root, second)
        result = run_offline_history([self.root, second])
        self.assertEqual(result["round_count"], 2)
        self.assertFalse(result["all_ground_truth_used"])
        self.assertEqual(
            [item["result_status"] for item in result["rounds"]],
            ["offline_plan_ready", "offline_plan_ready"],
        )


if __name__ == "__main__":
    unittest.main()
