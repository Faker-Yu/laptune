import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.optimizer import (  # noqa: E402
    Candidate,
    propose,
    rank_candidates,
    score_metrics,
    score_multi_objective,
)
from smart_car_studio.optimizer_protocol import (  # noqa: E402
    MetricConstraint,
    ObjectiveSpec,
    SearchConstraints,
    SearchState,
)


class OptimizerTests(unittest.TestCase):
    def test_legacy_scalar_score_is_preserved(self):
        metrics = {
            "status": "completed",
            "lateral_error_rms": 0.1,
            "speed_error_rms": 0.2,
            "saturation_ratio": 0.1,
            "elapsed_s": 2.0,
        }
        self.assertAlmostEqual(score_metrics(metrics), 1.82)
        self.assertAlmostEqual(score_metrics({}), 100.0)

    def test_multi_objective_keeps_auditable_components(self):
        result = score_multi_objective(
            {
                "status": "completed",
                "tracking": 0.2,
                "time": 2.0,
            },
            [
                ObjectiveSpec("tracking", weight=10.0),
                ObjectiveSpec("time", weight=1.0),
            ],
        )
        self.assertAlmostEqual(result["score"], 4.0)
        self.assertEqual(result["objective_values"], {"tracking": 0.2, "time": 2.0})
        self.assertFalse(result["failed"])

    def test_fixed_structure_and_single_round_delta_are_enforced(self):
        def evaluate(parameters):
            return {
                "status": "completed",
                "control_structure": "steering_pd_v1",
                "lateral_error_rms": abs(parameters["kp"] - 1.0),
                "uncertainty": {"lateral_error_rms": 0.03},
            }

        result = propose(
            {"kp": 1.0},
            {"kp": (0.0, 2.0)},
            evaluate,
            seed=7,
            count=8,
            local_rounds=1,
            fixed_structure="steering_pd_v1",
            baseline_structure="steering_pd_v1",
            max_parameter_delta={"kp": 0.1},
            return_result=True,
        )
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.candidates)
        self.assertTrue(all(abs(item.parameter_delta["kp"]) <= 0.1 + 1e-12 for item in result.candidates))
        self.assertTrue(all(item.feasible for item in result.candidates))
        self.assertTrue(all(item.uncertainty["lateral_error_rms"] == 0.03 for item in result.candidates))

    def test_constraint_violation_is_reported_and_not_silently_dropped(self):
        result = propose(
            {"kp": 1.0},
            {"kp": (0.0, 2.0)},
            lambda _: {
                "status": "completed",
                "control_structure": "wrong_structure",
                "lateral_error_rms": 0.01,
            },
            count=1,
            local_rounds=0,
            constraints=SearchConstraints(
                fixed_structure="steering_pd_v1",
                baseline_structure="steering_pd_v1",
                metric_constraints=(MetricConstraint("lateral_error_rms", "<=", 0.005),),
            ),
            return_result=True,
        )
        self.assertEqual(len(result.candidates), 1)
        candidate = result.candidates[0]
        self.assertFalse(candidate.feasible)
        self.assertGreaterEqual(len(candidate.constraint_violations), 2)

    def test_failed_experiments_remain_in_ranked_results(self):
        candidates = rank_candidates(
            [
                Candidate("failed", {"kp": 1.0}, 0.0, "history", failed=True),
                Candidate("completed", {"kp": 0.8}, 4.0, "history"),
            ]
        )
        self.assertEqual({item.candidate_id for item in candidates}, {"failed", "completed"})
        self.assertEqual(candidates[0].candidate_id, "completed")
        self.assertTrue(candidates[1].failed)

    def test_evaluation_exception_becomes_a_failed_candidate(self):
        def evaluate(parameters):
            if parameters["kp"] == 1.0:
                raise RuntimeError("synthetic failure")
            return {"status": "completed", "lateral_error_rms": 0.2}

        result = propose(
            {"kp": 1.0},
            {"kp": (1.0, 1.0)},
            evaluate,
            count=1,
            local_rounds=0,
            return_result=True,
        )
        self.assertEqual(len(result.candidates), 1)
        self.assertTrue(result.candidates[0].failed)
        self.assertIn("evaluation_error", result.candidates[0].metrics)

    def test_cancel_checkpoint_json_round_trip_and_resume(self):
        calls = []

        def evaluate(parameters):
            calls.append(dict(parameters))
            return {
                "status": "completed",
                "lateral_error_rms": abs(parameters["kp"] - 0.3),
            }

        result = propose(
            {"kp": 0.8},
            {"kp": (0.0, 1.0)},
            evaluate,
            seed=11,
            count=6,
            local_rounds=1,
            cancel_check=lambda: len(calls) >= 3,
            search_id="checkpoint-test",
            return_result=True,
        )
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(len(result.candidates), 3)
        restored = SearchState.from_json(result.state.to_json())
        self.assertEqual(restored.search_id, "checkpoint-test")
        self.assertEqual(restored.status, "cancelled")

        resumed = propose({}, {}, evaluate, state=restored, return_result=True)
        self.assertEqual(resumed.status, "completed")
        self.assertEqual(len(resumed.candidates), 7)
        self.assertEqual(len({item.candidate_id for item in resumed.candidates}), 7)

    def test_history_failure_is_included_in_new_search(self):
        history = [
            {
                "candidate_id": "old-failure",
                "parameters": {"kp": 0.5},
                "metrics": {"status": "failed", "lateral_error_rms": 0.0},
            },
            {
                "candidate_id": "old-success",
                "parameters": {"kp": 0.4},
                "metrics": {"status": "completed", "lateral_error_rms": 0.4},
            },
        ]
        result = propose(
            {"kp": 0.4},
            {"kp": (0.0, 1.0)},
            lambda _: {"status": "completed", "lateral_error_rms": 0.3},
            count=1,
            local_rounds=0,
            history=history,
            return_result=True,
        )
        self.assertEqual(len(result.candidates), 3)
        self.assertIn("old-failure", {item.candidate_id for item in result.candidates})
        self.assertTrue(any(item.failed for item in result.candidates))


if __name__ == "__main__":
    unittest.main()
