from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
REPO_ROOT = ROOT.parent
sys.path.insert(0, str(ROOT))

from smart_car_studio.agent_flow import build_agent_plan, review_optimizer  # noqa: E402


EXAMPLE_RUN = ROOT / "examples" / "run-0001"


def complete_report() -> dict:
    """构造一个完整快照，专门覆盖优化器审查分支。"""

    report = {
        "schema_version": "smart-car-offline/v1",
        "record_type": "RunAnalysis",
        "run_id": "run-t006",
        "run_ids": ["run-t006"],
        "created_at": "2026-10-14T00:00:00Z",
        "control_structure": "steering_pd_v1",
        "random_seed": 6,
        "metrics": {
            "status": "completed",
            "lateral_error_rms": 0.04,
            "speed_error_rms": 0.03,
            "saturation_ratio": 0.05,
            "visual_valid_ratio": 0.99,
        },
        "missing_data": [],
        "missing_series": [],
        "validation": {"valid": True},
        "manifest": {
            "run_id": "run-t006",
            "track_id": "oval",
            "scenario_id": "baseline",
            "parameter_version": "params-t006",
            "vehicle_profile_version": "vehicle-t006",
        },
        "parameter_version": "params-t006",
        "vehicle_profile_version": "vehicle-t006",
        "parameter_snapshot": {
            "control_structure": "steering_pd_v1",
            "speed": {
                "kp": 1.0,
                "ki": 0.1,
            },
            "steering": {
                "kp": 1.0,
                "kd": 0.1,
            },
            "parameter_units": {
                "speed.kp": "1",
                "speed.ki": "1/s",
                "steering.kp": "1",
                "steering.kd": "s",
            },
        },
        "vehicle_profile": {"vehicle_profile_version": "vehicle-t006"},
        "firmware_snapshot": {"control_structure": "steering_pd_v1"},
        "restore_files": ["parameters.json"],
        "trajectory_layer_status": "unavailable",
        "evidence": [],
    }
    return report


class T006OrchestrationTests(unittest.TestCase):
    def test_missing_optimizer_and_sandbox_are_explicitly_pending(self):
        plan = build_agent_plan(complete_report())

        self.assertEqual(plan["optimizer_review"]["status"], "awaiting_result")
        self.assertEqual(plan["sandbox_review"]["status"], "unavailable")
        self.assertEqual(plan["next_experiment"]["status"], "offline_plan_only")
        self.assertTrue(plan["next_experiment"]["stop_conditions"])
        self.assertTrue(plan["next_experiment"]["rollback_config"])
        self.assertFalse(plan["authority"]["real_vehicle_action_allowed"])
        self.assertTrue(plan["authority"]["requires_human_review"])
        self.assertTrue(plan["authority"]["offline_only"])

    def test_optimizer_candidates_are_checked_against_requested_bounds(self):
        plan = build_agent_plan(complete_report())
        request = plan["optimizer_request"]
        self.assertIsNotNone(request)

        result = review_optimizer(
            request,
            {
                "ranked_candidates": [
                    {
                        "parameters": {"steering.kp": 1.1, "steering.kd": 0.11,
                                       "speed.kp": 1.0, "speed.ki": 0.1},
                        "predicted_metrics": {"lateral_error_rms": 0.03},
                        "uncertainty": {"lateral_error_rms": 0.01},
                    },
                    {
                        "parameters": {"steering.kp": 999.0, "steering.kd": 0.11,
                                       "speed.kp": 1.0, "speed.ki": 0.1},
                        "predicted_metrics": {},
                        "uncertainty": {},
                    },
                    {
                        "parameters": {"steering.kp": 1.1},
                        "predicted_metrics": {},
                        "uncertainty": {},
                    },
                ]
            },
        )

        self.assertEqual(result["status"], "ready_for_review")
        self.assertEqual(len(result["accepted_candidates"]), 1)
        self.assertEqual(len(result["rejected_candidates"]), 2)
        self.assertTrue(result["accepted_candidates"][0]["requires_human_review"])

    def test_sandbox_support_is_low_weight_and_never_real_validation(self):
        plan = build_agent_plan(
            complete_report(),
            sandbox_result={
                "basis": "simulation_only",
                "candidate_id": "candidate-1",
                "baseline_metrics": {
                    "lateral_error_rms": 0.04,
                    "speed_error_rms": 0.03,
                    "completion_rate": 0.8,
                    "saturation_ratio": 0.2,
                },
                "candidate_metrics": {
                    "lateral_error_rms": 0.03,
                    "speed_error_rms": 0.02,
                    "completion_rate": 1.0,
                    "saturation_ratio": 0.1,
                },
                "holdout_metrics": {"lateral_error_rms": 0.035},
            },
        )

        review = plan["sandbox_review"]
        self.assertEqual(review["status"], "supportive")
        self.assertEqual(review["basis"], "simulation_only")
        self.assertEqual(review["decision_weight"], "supporting_only")
        self.assertFalse(review["real_vehicle_validation"])
        self.assertFalse(plan["authority"]["real_vehicle_action_allowed"])

    def test_contradictory_sandbox_is_reported_without_rejecting_real_vehicle_data(self):
        plan = build_agent_plan(
            complete_report(),
            sandbox_result={
                "baseline_metrics": {"lateral_error_rms": 0.04},
                "candidate_metrics": {"lateral_error_rms": 0.06},
            },
        )

        review = plan["sandbox_review"]
        self.assertEqual(review["status"], "contradictory")
        self.assertEqual(review["basis"], "simulation_only")
        self.assertFalse(review["real_vehicle_validation"])
        self.assertIn("lateral_error_rms", review["contradicts"][0])

    def test_references_are_role_separated_and_local(self):
        plan = build_agent_plan(complete_report())
        references = plan["references"]

        self.assertTrue(references)
        self.assertTrue(any(item["role"] == "theory_guidance" for item in references))
        self.assertTrue(any(item["role"] == "experience_guidance" for item in references))
        for item in references:
            self.assertIn("id", item)
            self.assertIn("path", item)
            self.assertIn("limitation", item)
            self.assertNotEqual(item["role"], "observed_evidence")

    def test_cli_orchestrate_returns_structured_plan(self):
        command = [
            sys.executable,
            "-m",
            "smart_car_studio.cli",
            "orchestrate",
            str(EXAMPLE_RUN),
        ]
        result = subprocess.run(
            command,
            cwd=REPO_ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["authority"]["offline_only"], True)
        self.assertIn("next_experiment", payload)
        self.assertIn("optimizer_review", payload)
        self.assertIn("sandbox_review", payload)


if __name__ == "__main__":
    unittest.main()
