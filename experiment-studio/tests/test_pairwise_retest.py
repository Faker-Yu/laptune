import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "qa"))

from pairwise_retest import retest  # noqa: E402
from smart_car_studio.schemas import write_json  # noqa: E402
from smart_car_studio.virtual_data import VirtualExperimentConfig, generate_experiment  # noqa: E402
from smart_car_studio.virtual_data.evaluator import flatten_tuning_parameters  # noqa: E402
from smart_car_studio.schemas import load_json  # noqa: E402


class PairwiseRetestTests(unittest.TestCase):
    def test_new_runs_and_private_truth_are_separate(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = generate_experiment(
                root / "source",
                VirtualExperimentConfig(run_id="source", track_id="straight",
                                        duration_s=1.0, seed=17),
            )
            manifest = load_json(source / "manifest.json")
            baseline = flatten_tuning_parameters(load_json(source / "parameters.json"))
            candidate = dict(baseline, **{"speed.left_kp": baseline["speed.left_kp"] + 0.01})
            write_json(source / "optimizer-result.json", {
                "run_id": "source", "fixed_structure": manifest["control_structure"],
                "basis": "synthetic_model_assumption",
                "full_baseline_parameters": baseline,
                "approved_parameter_names": ["speed.left_kp"],
                "ranked_candidates": [{
                    "candidate_id": "candidate-1", "source": "local",
                    "feasible": True, "failed": False, "parameters": candidate,
                }],
            })
            output = root / "retest"
            report = retest(source, output, "candidate-1", tracks=("straight",), seeds=(901,))
            self.assertEqual(len(report["pairs"]), 1)
            self.assertIn(report["disposition"], {
                "eligible_for_human_review", "reject_or_redesign_candidate",
            })
            self.assertTrue((output / "public" / "candidate-straight-901" / "manifest.json").exists())
            self.assertFalse((output / "public" / "candidate-straight-901" / "ground-truth.json").exists())
            self.assertTrue((output / "private" / "candidate-straight-901" / "ground-truth.json").exists())
            with self.assertRaises(FileExistsError):
                retest(source, output, "candidate-1", tracks=("straight",), seeds=(901,))
