from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.agent_runtime import run_agent_for_directory  # noqa: E402
from smart_car_studio.offline_pipeline import run_offline_pipeline  # noqa: E402
from smart_car_studio.schemas import write_json  # noqa: E402
from smart_car_studio.virtual_data import FaultConfig, VirtualExperimentConfig, generate_experiment  # noqa: E402
from smart_car_studio.virtual_data.evaluator import (  # noqa: E402
    VirtualEvaluationError, evaluate_baseline,
)
from smart_car_studio.virtual_data.search import run_virtual_search  # noqa: E402


class VirtualOptimizerTests(unittest.TestCase):
    def _new_run(self, parent: Path, *, seed: int = 17) -> Path:
        return generate_experiment(
            parent / "run",
            VirtualExperimentConfig(
                run_id="virtual-run-0001",
                seed=seed,
                duration_s=1.0,
                sample_period_s=0.1,
            ),
        )

    def _request(self, run_dir: Path) -> dict:
        request = run_agent_for_directory(run_dir)["decision"]["optimizer_request"]
        self.assertIsInstance(request, dict)
        self.assertTrue(request["enabled"])
        return request

    def _search(self, run_dir: Path) -> dict:
        return run_virtual_search(
            run_dir,
            self._request(run_dir),
            count=2,
            local_rounds=0,
            holdout_seeds=(101,),
        )

    def test_fixed_seed_search_is_reproducible(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory)
            first = self._new_run(parent / "first")
            second = self._new_run(parent / "second")

            first_result = self._search(first)
            second_result = self._search(second)

            self.assertEqual(
                json.dumps(first_result, ensure_ascii=False, sort_keys=True),
                json.dumps(second_result, ensure_ascii=False, sort_keys=True),
            )
            self.assertEqual(first_result["seed"], 17)
            self.assertEqual(first_result["holdout_seeds"], [101])
            self.assertEqual(first_result["candidate_count"], 2)
            self.assertIn("uncertainty", first_result["ranked_candidates"][0])

    def test_candidate_evaluation_uses_public_metrics_after_generation(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = generate_experiment(
                Path(directory) / "run",
                VirtualExperimentConfig(
                    seed=17,
                    duration_s=2.0,
                    sample_period_s=0.1,
                    track_id="combined",
                ),
            )
            metrics = json.loads((run_dir / "metrics.json").read_text(encoding="utf-8"))
            self.assertGreater(metrics["lateral_error_samples"], 0)
            result = self._search(run_dir)
            self.assertEqual(result["failed_candidate_count"], 0)
            self.assertTrue(
                all(
                    candidate["predicted_metrics"]["lateral_error_rms"] is not None
                    for candidate in result["ranked_candidates"]
                )
            )

    def test_offline_pipeline_explicitly_reports_ground_truth_unused(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = self._new_run(Path(directory))
            result = run_offline_pipeline(run_dir)

            self.assertFalse(result["audit"]["ground_truth_used"])
            optimizer_result = result["optimizer_result"]
            self.assertIsInstance(optimizer_result, dict)
            self.assertEqual(optimizer_result["basis"], "synthetic_model_assumption")
            self.assertTrue((run_dir / "optimizer-result.json").exists())
            self.assertFalse(
                any(
                    "ground-truth" in json.dumps(candidate, ensure_ascii=False)
                    for candidate in optimizer_result["ranked_candidates"]
                )
            )

    def test_failed_run_is_blocked_before_search(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = self._new_run(Path(directory))
            request = self._request(run_dir)
            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["status"] = "failed"
            manifest["stop_reason"] = "virtual_fault"
            write_json(manifest_path, manifest)

            with self.assertRaises(VirtualEvaluationError):
                run_virtual_search(
                    run_dir,
                    request,
                    count=1,
                    local_rounds=0,
                    holdout_seeds=(),
                )

    def test_corrupt_run_is_blocked_before_search(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = self._new_run(Path(directory))
            request = self._request(run_dir)
            telemetry_path = run_dir / "telemetry.csv"
            telemetry_path.write_text(
                telemetry_path.read_text(encoding="utf-8") + "corrupt,row\n",
                encoding="utf-8",
            )

            with self.assertRaises(VirtualEvaluationError):
                run_virtual_search(
                    run_dir,
                    request,
                    count=1,
                    local_rounds=0,
                    holdout_seeds=(),
                )

    def test_optimizer_request_rejects_range_outside_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = self._new_run(Path(directory))
            request = self._request(run_dir)
            invalid_request = copy.deepcopy(request)
            parameter = invalid_request["parameters"][0]
            baseline = float(parameter["range"][0])
            parameter["range"] = [baseline + 0.01, baseline + 0.02]

            with self.assertRaises(VirtualEvaluationError):
                run_virtual_search(
                    run_dir,
                    invalid_request,
                    count=1,
                    local_rounds=0,
                    holdout_seeds=(),
                )

    def test_declared_fault_is_replayed_without_truth_access(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            faulted = generate_experiment(
                root / "faulted",
                VirtualExperimentConfig(duration_s=2, seed=17,
                                        fault=FaultConfig(saturation_after_s=0.0),
                                        public_fault_assumption=FaultConfig(saturation_after_s=0.0)),
            )
            clean = generate_experiment(
                root / "clean", VirtualExperimentConfig(duration_s=2, seed=17)
            )
            (faulted / "ground-truth.json").unlink()
            (faulted / "marker-ground-truth.csv").unlink()
            bad = evaluate_baseline(faulted, holdout_seeds=(101,))
            good = evaluate_baseline(clean, holdout_seeds=(101,))
            self.assertEqual(bad["fault_active_ratio"], 1.0)
            self.assertEqual(bad["holdout_metrics"][0]["fault_active_ratio"], 1.0)
            self.assertEqual(bad["status"], "failed")
            self.assertTrue(bad["failure"])
            self.assertNotEqual(bad["speed_error_rms"], good["speed_error_rms"])
            self.assertEqual(bad["evidence_type"], "synthetic_model_assumption")

    def test_hidden_fault_not_promoted_to_public_assumption(self):
        with tempfile.TemporaryDirectory() as directory:
            root = generate_experiment(
                Path(directory) / "run",
                VirtualExperimentConfig(fault=FaultConfig(steering_bias_rad=0.123)),
                truth_dir=Path(directory) / "private",
            )
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            truth = json.loads((Path(directory) / "private/ground-truth.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["public_model_assumption"]["fault"]["steering_bias_rad"], 0.0)
            self.assertEqual(truth["injected_fault"]["steering_bias_rad"], 0.123)
            result = evaluate_baseline(root)
            self.assertEqual(result["public_model_id"], manifest["public_model_assumption"]["model_id"])

    def test_unknown_public_model_rejected_and_failure_sample_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            run_dir = self._new_run(Path(directory))
            request = self._request(run_dir)
            manifest_path = run_dir / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest.pop("public_model_assumption")
            write_json(manifest_path, manifest)
            with self.assertRaises(VirtualEvaluationError):
                run_virtual_search(run_dir, request, count=1, local_rounds=0, holdout_seeds=())

            manifest["public_model_assumption"] = {
                "model_id": "virtual-bicycle-pi-pd/v2",
                "source": "declared_synthetic",
                "scope": "counterfactual_synthetic_only",
                "fault": vars(FaultConfig()),
            }
            write_json(manifest_path, manifest)
            request["parameters"][0]["range"] = [-2.0, 2.0]
            result = run_virtual_search(run_dir, request, count=2, local_rounds=0, holdout_seeds=())
            self.assertEqual(len(result["ranked_candidates"]), 2)
            self.assertIn("evaluation_scope", result)

    def test_subset_search_replays_full_snapshot_without_touching_fixed_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._new_run(Path(directory))
            request = self._request(root)
            request["parameters"] = request["parameters"][:2]
            result = run_virtual_search(root, request, count=2, local_rounds=0, holdout_seeds=())
            self.assertEqual(result["candidate_count"], 2)
            approved = set(result["approved_parameter_names"])
            baseline = result["full_baseline_parameters"]
            self.assertEqual(approved, set(result["baseline_parameters"]))
            self.assertLess(len(approved), len(baseline))
            for candidate in result["ranked_candidates"]:
                self.assertEqual(set(candidate["searched_parameters"]), approved)
                self.assertEqual(candidate["parameters"], candidate["full_parameters"])
                self.assertFalse(candidate["failed"], candidate["metrics"])
                self.assertEqual(set(candidate["full_parameters"]), set(baseline))
                self.assertTrue(all(
                    candidate["full_parameters"][name] == value
                    for name, value in baseline.items() if name not in approved
                ))

    def test_failed_evaluations_remain_ranked_with_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._new_run(Path(directory))
            request = self._request(root)
            with patch(
                "smart_car_studio.virtual_data.evaluator._candidate_metrics",
                side_effect=RuntimeError("synthetic replay failed"),
            ):
                result = run_virtual_search(root, request, count=2, local_rounds=0, holdout_seeds=())
            self.assertEqual(result["failed_candidate_count"], 2)
            self.assertEqual(result["candidate_count"], 2)
            self.assertTrue(all(
                item["failed"] and "synthetic replay failed" in item["metrics"]["evaluation_error"]
                for item in result["ranked_candidates"]
            ))


if __name__ == "__main__":
    unittest.main()
