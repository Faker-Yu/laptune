import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.server import Handler  # noqa: E402


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.experiments = Path(cls.temp_dir.name) / "experiments"
        cls.experiments.mkdir()
        shutil.copytree(ROOT / "examples" / "run-0001", cls.experiments / "run-0001")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.httpd.experiments_root = cls.experiments
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base_url = f"http://127.0.0.1:{cls.httpd.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        cls.temp_dir.cleanup()

    @classmethod
    def get_json(cls, path, params=None):
        query = f"?{urlencode(params)}" if params else ""
        with urlopen(cls.base_url + path + query, timeout=3) as response:
            return response.status, response.headers, json.loads(response.read().decode("utf-8"))

    @classmethod
    def post_json(cls, path, value):
        payload = json.dumps(value).encode("utf-8")
        return cls.post_raw(path, payload)

    @classmethod
    def post_raw(cls, path, payload, *, content_length=None):
        request = Request(
            cls.base_url + path,
            data=payload,
            headers={
                "Content-Type": "application/json",
                **(
                    {"Content-Length": str(content_length)}
                    if content_length is not None
                    else {}
                ),
            },
            method="POST",
        )
        with urlopen(request, timeout=3) as response:
            return response.status, response.headers, json.loads(response.read().decode("utf-8"))

    def assert_json_error(self, method, path, value=None):
        with self.subTest(method=method, path=path):
            request = Request(
                self.base_url + path,
                data=(json.dumps(value).encode("utf-8") if value is not None else None),
                headers={"Content-Type": "application/json"} if value is not None else {},
                method=method,
            )
            with self.assertRaises(HTTPError) as context:
                urlopen(request, timeout=3)
            payload = json.loads(context.exception.read().decode("utf-8"))
            self.assertFalse(payload["ok"])
            return context.exception.code, payload

    def test_health_and_ui(self):
        status, _, value = self.get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(value["ok"])
        self.assertTrue(value["offline_only"])
        self.assertFalse(value["real_vehicle_action_allowed"])
        self.assertEqual(value["network_access"], "disabled")
        self.assertTrue(value["human_review_required"])
        self.assertEqual(value["experiments_root"], str(self.experiments.resolve()))
        with urlopen(self.base_url + "/", timeout=3) as response:
            html = response.read().decode("utf-8")
        self.assertIn("智能车离线实验工作台", html)
        self.assertIn("/api/runs", html)
        self.assertIn("/api/orchestrate", html)
        self.assertIn("/api/codex-summary", html)
        self.assertEqual(
            len(re.findall(r'\bid=["\']detail["\']', html)),
            1,
            "UI 必须只有一个 detail 节点，避免报告渲染目标不确定",
        )
        self.assertIn("class=\"toolbar workflow-actions\"", html)
        self.assertNotIn(
            'style="width:100%;grid-template-columns:repeat(3',
            html,
            "工作流布局不能通过内联样式绕过移动端媒体查询",
        )
        self.assertIn("@media (max-width: 700px)", html)

    def test_ui_has_all_offline_workflow_routes(self):
        with urlopen(self.base_url + "/", timeout=3) as response:
            html = response.read().decode("utf-8")
        for route in (
            "/api/validate",
            "/api/analyze",
            "/api/orchestrate",
            "/api/optimizer",
            "/api/sandbox/replay",
            "/api/agent/session",
        ):
            self.assertIn(route, html)

    def test_new_offline_routes_have_security_envelope(self):
        for path, value in (
            ("/api/analyze", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/validate", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/generate", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/orchestrate", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/optimizer", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/sandbox/replay", {"root": str(self.experiments), "run_dir": "run-0001"}),
            ("/api/agent/session", {"root": str(self.experiments), "run_dir": "run-0001"}),
        ):
            with self.subTest(path=path):
                status, _, payload = self.post_json(path, value)
                self.assertEqual(status, 200)
                self.assertTrue(payload["offline_only"])
                self.assertFalse(payload["real_vehicle_action_allowed"])
                self.assertEqual(payload["network_access"], "disabled")
                self.assertTrue(payload["human_review_required"])

        status, _, payload = self.post_json(
            "/api/compare",
            {"root": str(self.experiments), "run_ids": ["run-0001"]},
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["round_count"], 1)
        self.assertTrue(payload["offline_only"])

        status, _, payload = self.get_json("/api/knowledge")
        self.assertEqual(status, 200)
        self.assertIn("references", payload)
        self.assertTrue(payload["references"])
        self.assertTrue(payload["offline_only"])

    def test_optimizer_route_runs_virtual_search_without_external_result(self):
        from smart_car_studio.virtual_data import VirtualExperimentConfig, generate_experiment

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            generate_experiment(
                root / "run-virtual",
                VirtualExperimentConfig(
                    run_id="run-virtual",
                    track_id="combined",
                    duration_s=2.0,
                    sample_period_s=0.1,
                    seed=17,
                ),
            )
            httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            httpd.experiments_root = root
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                payload = json.dumps(
                    {"root": str(root), "run_dir": "run-virtual"}
                ).encode("utf-8")
                request = Request(
                    f"http://127.0.0.1:{httpd.server_address[1]}/api/optimizer",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urlopen(request, timeout=30) as response:
                    value = json.loads(response.read().decode("utf-8"))
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(timeout=2)

            self.assertEqual(value["optimizer_review"]["status"], "ready_for_review")
            self.assertGreater(value["optimizer_result"]["candidate_count"], 0)
            self.assertEqual(value["optimizer_result"]["failed_candidate_count"], 0)
            self.assertTrue(value["offline_only"])
            self.assertFalse(value["real_vehicle_action_allowed"])
            self.assertIn("agent_session", value)
            self.assertTrue((root / "run-virtual" / "offline-pipeline.json").exists())
            self.assertTrue((root / "run-virtual" / "agent-session.json").exists())
            self.assertTrue((root / "run-virtual" / "optimizer-result.json").exists())

    def test_new_routes_reject_bad_inputs_and_escape(self):
        for path in ("/api/generate", "/api/validate", "/api/orchestrate",
                     "/api/optimizer", "/api/sandbox/replay", "/api/agent/session"):
            status, payload = self.assert_json_error(
                "POST", path, {"run_dir": "../outside"}
            )
            self.assertEqual(status, 400)
            self.assertFalse(payload["real_vehicle_action_allowed"])
        self.assert_json_error("POST", "/api/orchestrate", {
            "run_dir": "run-0001", "optimizer_result": []
        })
        self.assert_json_error("POST", "/api/sandbox/replay", {
            "run_dir": "run-0001", "limit": {}
        })

    def test_saved_report_cannot_override_permissions(self):
        path = self.experiments / "run-0001" / "analysis-report.json"
        original = path.read_bytes()
        try:
            value = json.loads(original)
            value.update(offline_only=False, real_vehicle_action_allowed=True,
                         network_access="enabled", human_review_required=False)
            path.write_text(json.dumps(value), encoding="utf-8")
            _, _, payload = self.get_json("/api/report", {"run_id": "run-0001"})
            self.assertTrue(payload["offline_only"])
            self.assertFalse(payload["real_vehicle_action_allowed"])
            self.assertEqual(payload["network_access"], "disabled")
            self.assertTrue(payload["human_review_required"])
        finally:
            path.write_bytes(original)

    def test_scan_runs(self):
        status, _, value = self.get_json("/api/runs")
        self.assertEqual(status, 200)
        self.assertEqual(value["run_count"], 1)
        self.assertEqual(value["runs"][0]["run_id"], "run-0001")
        self.assertEqual(value["runs"][0]["trajectory"]["samples"], 5)
        self.assertEqual(value["runs"][0]["report_source"], "saved")

    def test_codex_summary_is_run_scoped_and_explicit_when_missing(self):
        status, _, value = self.get_json("/api/codex-summary", {"run_id": "run-0001"})
        self.assertEqual(status, 200)
        self.assertEqual(value["status"], "not_started")
        self.assertIsNone(value["layers"])
        self.assertFalse(value["real_vehicle_action_allowed"])
        self.assertEqual(self.assert_json_error("GET", "/api/codex-summary")[0], 400)
        self.assertEqual(self.assert_json_error("GET", "/api/codex-summary?run_id=../outside")[0], 400)

    def test_manifest_run_id_can_differ_from_archive_directory(self):
        alias = self.experiments / "case-001"
        shutil.copytree(self.experiments / "run-0001", alias)
        try:
            manifest_path = alias / "manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["run_id"] = "opaque-vx-test"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            _, _, summary = self.get_json("/api/codex-summary", {"run_id": "opaque-vx-test"})
            self.assertEqual(summary["status"], "not_started")
            _, _, run = self.get_json("/api/run", {"run_id": "opaque-vx-test"})
            self.assertEqual(run["summary"]["directory"], "case-001")
            _, _, validation = self.post_json("/api/validate", {
                "root": str(self.experiments), "run_dir": "opaque-vx-test",
            })
            self.assertIn("valid", validation)
        finally:
            shutil.rmtree(alias)

    def test_generate_new_run_without_overwriting_existing(self):
        name = "generated-smoke"
        try:
            _, _, value = self.post_json("/api/generate", {
                "root": str(self.experiments), "run_dir": name,
                "track_id": "straight", "duration": 1.0,
            })
            self.assertEqual(value["status"], "generated")
            self.assertTrue((self.experiments / name / "manifest.json").is_file())
            _, _, repeat = self.post_json("/api/generate", {
                "root": str(self.experiments), "run_dir": name,
            })
            self.assertEqual(repeat["status"], "pending")
            self.assertEqual(self.assert_json_error(
                "POST", "/api/generate", {"run_dir": "../outside"}
            )[0], 400)
        finally:
            shutil.rmtree(self.experiments / name, ignore_errors=True)

    def test_run_report_trajectory_and_replay(self):
        params = {"run_id": "run-0001", "include": "trajectory"}
        status, _, value = self.get_json("/api/run", params)
        self.assertEqual(status, 200)
        self.assertEqual(value["report"]["run_id"], "run-0001")
        self.assertEqual(len(value["trajectory"]), 5)

        status, _, value = self.get_json("/api/trajectory", {"run_id": "run-0001", "limit": 2})
        self.assertEqual(status, 200)
        self.assertEqual(value["samples"], 2)

        status, _, value = self.get_json("/api/replay", {"run_id": "run-0001"})
        self.assertEqual(status, 200)
        self.assertIn("telemetry", value["series"])
        self.assertIn("overhead", value["series"])

    def test_report_download_and_export(self):
        status, headers, value = self.get_json("/api/report", {"run_id": "run-0001", "download": "1"})
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))
        self.assertEqual(value["run_id"], "run-0001")

        report_path = self.experiments / "run-0001" / "analysis-report.json"
        report_path.unlink()
        self.assertFalse(report_path.exists())
        status, _, value = self.post_json("/api/export-report", {"root": str(self.experiments), "run_id": "run-0001"})
        self.assertEqual(status, 200)
        self.assertTrue(value["ok"])
        self.assertTrue(report_path.exists())

    def test_missing_run_returns_json_error(self):
        with self.assertRaises(HTTPError) as context:
            self.get_json("/api/run", {"run_id": "missing"})
        self.assertEqual(context.exception.code, 404)
        value = json.loads(context.exception.read().decode("utf-8"))
        self.assertFalse(value["ok"])
        self.assertIn("找不到 run", value["error"])

    def test_configured_root_cannot_be_overridden_or_escaped(self):
        outside = Path(self.temp_dir.name) / "experiments-copy"
        outside.mkdir()
        with self.assertRaises(HTTPError) as context:
            self.get_json("/api/runs", {"root": str(outside)})
        self.assertEqual(context.exception.code, 400)
        self.assert_json_error(
            "POST",
            "/api/analyze",
            {"root": str(self.experiments), "run_dir": "../experiments-copy"},
        )
        self.assert_json_error(
            "POST",
            "/api/export-report",
            {"root": str(self.experiments), "run_id": "../experiments-copy"},
        )

    def test_empty_root_and_bad_neighbor_are_reported_without_blocking_valid_run(self):
        bad = self.experiments / "bad-run"
        bad.mkdir()
        (bad / "manifest.json").write_text("{not-json", encoding="utf-8")
        status, _, value = self.get_json("/api/runs")
        self.assertEqual(status, 200)
        self.assertEqual(value["run_count"], 1)
        self.assertEqual(len(value["errors"]), 1)

        original_root = self.httpd.experiments_root
        empty = Path(self.temp_dir.name) / "empty-experiments"
        empty.mkdir()
        self.httpd.experiments_root = empty
        try:
            status, _, value = self.get_json("/api/runs")
            self.assertEqual(status, 200)
            self.assertTrue(value["empty"])
            self.assertEqual(value["runs"], [])
            self.assertIn("未找到", value["message"])
        finally:
            self.httpd.experiments_root = original_root

    def test_symlinked_archive_inputs_are_rejected(self):
        run = self.experiments / "run-0001"
        link_run = self.experiments / "linked-run"
        link_run.symlink_to(run, target_is_directory=True)
        try:
            status, _, value = self.get_json("/api/runs")
            self.assertEqual(status, 200)
            self.assertTrue(any(item["directory"] == "linked-run" for item in value["errors"]))
            self.assert_json_error("GET", "/api/run?run_id=linked-run")
        finally:
            link_run.unlink()

        manifest = run / "manifest.json"
        manifest_real = run / "manifest.real.json"
        manifest.rename(manifest_real)
        manifest.symlink_to(manifest_real)
        try:
            self.assert_json_error("GET", "/api/report?run_id=run-0001")
        finally:
            manifest.unlink()
            manifest_real.rename(manifest)

        telemetry = run / "telemetry.csv"
        telemetry_real = run / "telemetry.real.csv"
        telemetry.rename(telemetry_real)
        telemetry.symlink_to(telemetry_real)
        try:
            self.assert_json_error("GET", "/api/replay?run_id=run-0001")
        finally:
            telemetry.unlink()
            telemetry_real.rename(telemetry)

    def test_invalid_body_routes_and_limits_return_json_errors(self):
        status, payload = self.assert_json_error("POST", "/api/analyze", ["not", "object"])
        self.assertEqual(status, 400)
        self.assertIn("JSON 对象", payload["error"])
        status, _ = self.assert_json_error("POST", "/api/analyze", {"run_dir": ""})
        self.assertEqual(status, 400)

        self.assert_json_error("GET", "/api/trajectory?run_id=run-0001&limit=0")
        self.assert_json_error("GET", "/api/replay?run_id=run-0001&limit=-1")
        status, payload = self.assert_json_error("GET", "/not-an-api")
        self.assertEqual(status, 404)
        self.assertIn("找不到接口", payload["error"])

    def test_nested_diagnosis_report_is_preserved(self):
        path = self.experiments / "run-0001" / "analysis-report.json"
        original = path.read_bytes()
        report = {
            "schema_version": "smart-car-offline/v1",
            "record_type": "DiagnosisReport",
            "run_ids": ["run-0001"],
            "diagnosis_level": "parameter",
            "primary_hypothesis": {
                "id": "H1",
                "statement": "转向微分不足",
                "category": "parameter",
                "confidence": 0.8,
            },
            "recommended_action": {
                "type": "parameter_change",
                "objective": "降低出弯过冲",
            },
            "metrics": {"status": "completed"},
        }
        path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        try:
            status, _, value = self.get_json(
                "/api/run", {"run_id": "run-0001"}
            )
            self.assertEqual(status, 200)
            self.assertEqual(value["summary"]["diagnosis"]["record_type"], "DiagnosisReport")
            self.assertEqual(value["summary"]["diagnosis"]["primary_hypothesis"]["id"], "H1")
            self.assertEqual(value["report"]["recommended_action"]["type"], "parameter_change")
        finally:
            path.write_bytes(original)

    def test_ui_contains_nested_diagnosis_compatibility(self):
        with urlopen(self.base_url + "/", timeout=3) as response:
            html = response.read().decode("utf-8")
        self.assertIn("report.record_type === 'DiagnosisReport'", html)
        self.assertIn("report.diagnosis", html)
        self.assertIn("report.decision", html)


if __name__ == "__main__":
    unittest.main()
