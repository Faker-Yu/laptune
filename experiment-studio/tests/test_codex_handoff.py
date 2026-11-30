from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.codex_handoff import (  # noqa: E402
    HandoffError,
    build_codex_summary,
    mark_review_failed,
    prepare_handoff,
    record_review,
    run_codex_optimizer,
)
from smart_car_studio.schemas import write_json  # noqa: E402
from smart_car_studio.virtual_data import VirtualExperimentConfig, generate_experiment  # noqa: E402
from smart_car_studio.virtual_data.search import run_virtual_search  # noqa: E402


class CodexHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = generate_experiment(
            Path(self.temp_dir.name) / "run",
            VirtualExperimentConfig(run_id="handoff-run", duration_s=1.0,
                                    sample_period_s=0.1, seed=17),
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def _analysis(self, handoff, category="parameter", *, approve=False):
        stage = handoff["stage"]
        material = handoff["material"]
        source, field = {
            "trajectory": ("overhead", "time"),
            "control": ("telemetry", "time"),
            "candidate": ("optimizer_result", "candidate_count"),
            "safety": ("trajectory_observation", "judgment"),
        }[stage]
        evidence = {
            "source": source, "field": field, "interpretation": "当前层公开数据可直接核对",
        }
        if stage in {"trajectory", "control"}:
            evidence["row"] = 0
        references = []
        for role in ("theory_guidance", "experience_guidance"):
            ref = next(item for item in material["reference_material"] if item["role"] == role)
            references.append({
                "id": ref["id"], "line": ref["sections"][0]["line"],
                "application": "提供可检验解释", "applicability": "相同数据含义和采样定义",
                "limitation": "不证明当前车辆真实原因",
            })
        result = {
            "judgment": "仅能提出可验证的离线假设",
            "primary_hypothesis": {
                "statement": "当前现象可能与控制响应有关",
                "supporting_evidence": [evidence],
                "contradicting_evidence": [],
                "no_counterevidence_reason": "本层未提供独立反证，待下一轮区分",
            },
            "alternative_hypotheses": [{
                "statement": "也可能由观测误差造成",
                "distinguishing_prediction": "固定参数后观测误差仍变化",
            }],
            "missing_data": [],
            "distinguishing_experiment": {
                "change": "单一变量", "fixed": "车辆和赛道",
                "expected": "主假设与替代假设的指标分离", "stop": "数据失效即停",
            },
            "references": references,
        }
        if stage == "trajectory":
            result["observations"] = [{
                "statement": "俯拍记录存在", "evidence": [evidence],
            }]
        elif stage == "control":
            result.update({"category": category, "evidence": [evidence]})
            if category == "parameter":
                from smart_car_studio.report import build_report
                request = build_report(self.root)["decision"].get("optimizer_request")
                result["optimizer_approval"] = {
                    "approved": approve,
                    "reason": "仅在公开数据和程序门同时允许时搜索",
                    "fixed_structure": request.get("fixed_structure") if request else None,
                    "parameters": [item["name"] for item in request.get("parameters", [])
                                   if item["name"] in {"speed.left_kp", "speed.right_kp"}] if request else [],
                }
        elif stage == "candidate":
            result.update({
                "accepted_candidates": [], "rejected_candidates": [],
                "reason": "只可进入离线复测",
            })
        else:
            result.update({
                "recommended_action": "inspect_hardware",
                "verdict": "需区分实验", "issues": [],
                "stop_conditions": ["异常即停"],
                "rollback_config": {"baseline": "original"},
                "next_experiment": {"type": "offline_disambiguation"},
            })
        return result

    def _trajectory(self):
        handoff = prepare_handoff(self.root, "trajectory")
        self.assertEqual(handoff["status"], "ready", handoff)
        record_review(self.root, handoff, self._analysis(handoff))
        return handoff

    def _control(self, category="parameter", *, approve=False):
        self._trajectory()
        handoff = prepare_handoff(self.root, "control")
        record_review(self.root, handoff, self._analysis(handoff, category, approve=approve))
        return handoff

    def test_order_and_material_scope(self):
        observation = prepare_handoff(self.root, "trajectory")
        material = observation["material"]
        encoded = json.dumps(material, ensure_ascii=False)
        self.assertIn("overhead", material)
        self.assertEqual(material["trajectory_layer_status"], "available")
        self.assertEqual(material["overhead_calibration"]["marker_id"], 23)
        for forbidden in ("telemetry", "vision.csv", "imu.csv", "ground_truth",
                          "ground-truth", "optimizer_result", "parameter_snapshot"):
            self.assertNotIn(forbidden, encoded)
        with self.assertRaises(HandoffError):
            prepare_handoff(self.root, "control")
        self._control("hardware")
        control = prepare_handoff(self.root, "control")
        self.assertIn("telemetry", control["material"]["sensor_streams"])
        self.assertIn("trajectory_observation", control["material"])
        with self.assertRaises(HandoffError):
            prepare_handoff(self.root, "candidate")
        with self.assertRaises(HandoffError):
            run_codex_optimizer(self.root)
        safety = prepare_handoff(self.root, "safety")
        self.assertIsNone(safety["material"]["candidate_review"])
        record_review(self.root, safety, self._analysis(safety))
        summary = build_codex_summary(self.root)
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["next_experiment"]["type"], "offline_disambiguation")
        self.assertIn("第一层", (self.root / "codex-report.md").read_text(encoding="utf-8"))
        self.assertIn("第二层", (self.root / "codex-report.md").read_text(encoding="utf-8"))
        self.assertIn("第三层", (self.root / "codex-report.md").read_text(encoding="utf-8"))

    def test_candidate_requires_model_category_and_optimizer_output(self):
        self._control(approve=True)
        with self.assertRaises(HandoffError):
            prepare_handoff(self.root, "candidate")
        with self.assertRaises(HandoffError):
            prepare_handoff(self.root, "safety")
        from smart_car_studio.agent_runtime import run_agent_for_directory
        from smart_car_studio.codex_handoff import _approved_request
        from smart_car_studio.report import build_report
        from smart_car_studio.schemas import load_json
        diagnosis = load_json(self.root / "codex-analysis.json")["reviews"]["control"]["analysis"]
        request = _approved_request(build_report(self.root), diagnosis)
        result = run_virtual_search(self.root, request, count=2,
                                    local_rounds=0, holdout_seeds=())
        wrong = dict(result, run_id="other-run")
        write_json(self.root / "optimizer-result.json", wrong)
        with self.assertRaisesRegex(HandoffError, "本轮实验"):
            prepare_handoff(self.root, "candidate")
        write_json(self.root / "optimizer-result.json", result)
        handoff = prepare_handoff(self.root, "candidate")
        self.assertIn("optimizer_result", handoff["material"])
        self.assertLessEqual(len(handoff["material"]["optimizer_result"]["ranked_candidates"]), 3)
        self.assertEqual(handoff["material"]["optimizer_result"]["full_archive"], "optimizer-result.json")
        record_review(self.root, handoff, self._analysis(handoff))
        self.assertEqual(prepare_handoff(self.root, "safety")["status"], "ready")
        self.assertEqual(build_codex_summary(self.root)["status"], "模型分析未完成")

    def test_role_failure_and_stale_data_do_not_complete(self):
        self._trajectory()
        mark_review_failed(self.root, "control", "角色不可用")
        summary = build_codex_summary(self.root)
        self.assertEqual(summary["status"], "模型分析未完成")
        self.assertEqual(summary["reviews"]["control"]["status"], "failed")
        self.assertIsNone(summary["layers"]["diagnosis"])
        with self.assertRaises(HandoffError):
            prepare_handoff(self.root, "safety")
        telemetry = self.root / "telemetry.csv"
        telemetry.write_text(telemetry.read_text(encoding="utf-8") + "2,1,1\n",
                             encoding="utf-8")
        self.assertEqual(prepare_handoff(self.root, "control")["status"], "blocked")

    def test_changed_candidate_material_is_not_current_analysis(self):
        self._control(approve=True)
        from smart_car_studio.codex_handoff import _approved_request
        from smart_car_studio.report import build_report
        from smart_car_studio.schemas import load_json
        diagnosis = load_json(self.root / "codex-analysis.json")["reviews"]["control"]["analysis"]
        result = run_virtual_search(self.root, _approved_request(build_report(self.root), diagnosis),
                                    count=2, local_rounds=0, holdout_seeds=())
        write_json(self.root / "optimizer-result.json", result)
        handoff = prepare_handoff(self.root, "candidate")
        record_review(self.root, handoff, self._analysis(handoff))
        safety = prepare_handoff(self.root, "safety")
        record_review(self.root, safety, self._analysis(safety))
        self.assertEqual(build_codex_summary(self.root)["status"], "completed")
        write_json(self.root / "sandbox-trend.json", {
            "run_id": "handoff-run", "basis": "simulation_only",
            "pid_mapping_allowed": False, "runs": [{}, {}], "comparison": [{}],
        })
        summary = build_codex_summary(self.root, persist=False)
        self.assertEqual(summary["status"], "模型分析未完成")
        self.assertIn("candidate", summary["stale_stages"])
        self.assertIsNone(summary["candidate_parameters"])
        self.assertIsNone(summary["layers"]["solution"])

    def test_codex_optimizer_requires_model_parameter_diagnosis(self):
        with self.assertRaises(HandoffError):
            run_codex_optimizer(self.root)
        self._control("data")
        with self.assertRaises(HandoffError):
            run_codex_optimizer(self.root)

    def test_parameter_diagnosis_requires_explicit_scope_approval(self):
        self._control("parameter", approve=False)
        with self.assertRaisesRegex(HandoffError, "未批准"):
            run_codex_optimizer(self.root)
        with self.assertRaisesRegex(HandoffError, "未批准"):
            prepare_handoff(self.root, "candidate")
        safety = prepare_handoff(self.root, "safety")
        record_review(self.root, safety, self._analysis(safety))
        self.assertEqual(build_codex_summary(self.root)["status"], "completed")
        self.assertIsNone(build_codex_summary(self.root, persist=False)["candidate_parameters"])

    def test_sandbox_trend_is_not_candidate_validation(self):
        from smart_car_studio.codex_handoff import run_codex_sandbox
        from smart_car_studio.sandbox_review import review_sandbox
        from unittest.mock import patch
        self._control("hardware")
        with patch("smart_car_studio.sandbox_adapter.run_comparison", return_value={
            "source": "camera-car-sandbox/window.__sandbox.run",
            "runtime": {"browser": "test", "source_sha256": {"engine": "digest"}},
            "request": {"track": "oval", "seed": 17},
            "runs": [
                {"scenario": "baseline", "run": {"status": "completed", "metrics": {"rmsError": .1}}},
                {"scenario": "low_grip", "run": {"status": "failed", "metrics": {"rmsError": .3}}},
            ],
            "comparison": [{"scenario": "low_grip", "metric_delta": {"rmsError": .2}}],
            "limitation": "model only",
        }):
            trend = run_codex_sandbox(self.root)
        self.assertFalse(trend["pid_mapping_allowed"])
        self.assertEqual(review_sandbox({}, trend)["status"], "sensitivity_only")
        self.assertEqual(prepare_handoff(self.root, "safety")["material"]["sandbox_review"]["status"],
                         "sensitivity_only")
        with self.assertRaises(HandoffError):
            run_codex_optimizer(self.root)

    def test_hidden_truth_never_enters_handoff(self):
        self._trajectory()
        control = prepare_handoff(self.root, "control")
        encoded = json.dumps(control, ensure_ascii=False)
        self.assertNotIn("ground-truth", encoded)
        self.assertNotIn("true_fault", encoded)
        with self.assertRaises(HandoffError):
            record_review(self.root, control, {"ground_truth": "secret"})

    def test_evidence_source_and_reference_section_are_checked(self):
        handoff = prepare_handoff(self.root, "trajectory")
        bad = self._analysis(handoff)
        bad["observations"][0]["evidence"][0] = {
            "source": "telemetry", "row": 0, "field": "speed",
            "interpretation": "越层",
        }
        with self.assertRaisesRegex(HandoffError, "不能引用"):
            record_review(self.root, handoff, bad)
        bad = self._analysis(handoff)
        bad["references"][0]["line"] = 999999
        with self.assertRaisesRegex(HandoffError, "章节不存在"):
            record_review(self.root, handoff, bad)
        bad = self._analysis(handoff)
        bad["primary_hypothesis"]["supporting_evidence"][0]["row"] = 99999
        with self.assertRaisesRegex(HandoffError, "行号无效"):
            record_review(self.root, handoff, bad)

    def test_invalid_clock_and_vision_block_search(self):
        vision = self.root / "vision.csv"
        lines = vision.read_text(encoding="utf-8").splitlines()
        lines[2] = lines[1]
        vision.write_text("\n".join(lines) + "\n", encoding="utf-8")
        blocked = prepare_handoff(self.root, "trajectory")
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["stage"], "data_check")
        self.assertEqual(build_codex_summary(self.root)["status"], "data_blocked")

    def test_vision_failure_stays_outside_parameter_candidate_stage(self):
        from smart_car_studio.virtual_data.generator import FaultConfig
        other = generate_experiment(
            Path(self.temp_dir.name) / "vision-fail",
            VirtualExperimentConfig(run_id="vision-fail", duration_s=1.0,
                                    sample_period_s=0.1, seed=7,
                                    fault=FaultConfig(vision_dropout_probability=1.0)),
        )
        handoff = prepare_handoff(other, "trajectory")
        if handoff["status"] == "blocked":
            self.assertEqual(handoff["stage"], "data_check")
        else:
            self.assertNotIn("sensor_streams", handoff["material"])
            self.assertNotIn("parameter_snapshot", handoff["material"])


if __name__ == "__main__":
    unittest.main()
