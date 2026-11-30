from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).parents[1] / "qa" / "codex_cli_runner.py"
SPEC = importlib.util.spec_from_file_location("codex_cli_runner", SCRIPT)
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


def event(item: dict, kind: str = "item.completed") -> str:
    return json.dumps({"type": kind, "item": item})


def call(role: str, index: int) -> str:
    return event({"id": str(index), "type": "collab_tool_call",
                  "name": "spawn_agent", "arguments": {"agent_type": role}})


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "manifest.json").write_text(json.dumps({
            "run_id": "blind-1", "artifacts": {"telemetry": {"path": "telemetry.csv"}},
            "ground_truth_separate": True,
        }))
        (self.source / "telemetry.csv").write_text("time,speed\n0,1\n")
        (self.source / "ground-truth.json").write_text('{"true_fault": "secret"}')
        (self.source / "marker-ground-truth.csv").write_text("private\n")

    def test_public_allowlist_and_no_overwrite(self):
        target = self.root / "public"
        copied = runner.make_public_case(self.source, target)
        self.assertEqual(copied, ["manifest.json", "telemetry.csv"])
        self.assertFalse((target / "ground-truth.json").exists())
        self.assertFalse((target / "marker-ground-truth.csv").exists())
        self.assertNotIn("ground_truth_separate", (target / "manifest.json").read_text())
        with self.assertRaises(FileExistsError):
            runner.make_public_case(self.source, target)

    def test_rejects_symlink_truth_field_and_manifest_escape(self):
        (self.source / "telemetry.csv").unlink()
        (self.source / "telemetry.csv").symlink_to(self.source / "ground-truth.json")
        with self.assertRaisesRegex(ValueError, "符号链接"):
            runner.make_public_case(self.source, self.root / "public")
        (self.source / "telemetry.csv").unlink()
        (self.source / "telemetry.csv").write_text("time,true_fault\n0,1\n")
        with self.assertRaisesRegex(ValueError, "真值字段"):
            runner.make_public_case(self.source, self.root / "public-2")
        (self.source / "manifest.json").write_text(json.dumps({
            "artifacts": {"secret": {"path": "../../private.json"}}
        }))
        with self.assertRaisesRegex(ValueError, "白名单"):
            runner.make_public_case(self.source, self.root / "public-3")

    def _review(self, category="hardware"):
        public = self.root / "case"
        public.mkdir(exist_ok=True)
        reviews = {stage: {"status": "completed"} for stage in (
            ("trajectory", "control", "candidate", "safety") if category == "parameter"
            else ("trajectory", "control", "safety")
        )}
        reviews["control"]["analysis"] = {
            "category": category,
            "optimizer_approval": {"approved": category == "parameter"},
        }
        (public / "codex-analysis.json").write_text(json.dumps({"reviews": reviews}))
        (public / "codex-summary.json").write_text('{"status": "completed"}')
        return public

    def _events(self, parameter=False):
        lines = [json.dumps({"type": "thread.started", "thread_id": "fresh-1"}),
                 event({"id": "h1", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-handoff /tmp/public trajectory",
                        "aggregated_output": '{"status": "ready"}'}),
                 call(runner.ROLES[0], 1),
                 event({"id": "r1", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-record /tmp/public /tmp/h1 /tmp/a1"}),
                 event({"id": "h2", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-handoff /tmp/public control"}),
                 call(runner.ROLES[1], 2),
                 event({"id": "r2", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-record /tmp/public /tmp/h2 /tmp/a2"})]
        if parameter:
            lines += [event({"id": "3", "type": "command_execution",
                             "command": "python -m smart_car_studio.cli codex-optimize /tmp/public"}),
                      event({"id": "h3", "type": "command_execution",
                             "command": "python -m smart_car_studio.cli codex-handoff /tmp/public candidate"}),
                      call(runner.ROLES[2], 4)]
            lines.append(event({"id": "r3", "type": "command_execution",
                                "command": "python -m smart_car_studio.cli codex-record /tmp/public /tmp/h3 /tmp/a3"}))
        lines += [event({"id": "h4", "type": "command_execution",
                         "command": "python -m smart_car_studio.cli codex-handoff /tmp/public safety"}),
                  call(runner.ROLES[3], 5),
                  event({"id": "r4", "type": "command_execution",
                         "command": "python -m smart_car_studio.cli codex-record /tmp/public /tmp/h4 /tmp/a4"}),
                  event({"id": "s", "type": "command_execution",
                         "command": "python -m smart_car_studio.cli codex-summary /tmp/public"}),
                  json.dumps({"type": "turn.completed"})]
        return lines

    def test_mock_events_pass_gate_order_and_deduplicate(self):
        public = self._review("parameter")
        lines = self._events(parameter=True)
        lines.insert(3, call(runner.ROLES[0], 1))
        audit = runner.audit_events(lines, public)
        self.assertEqual(audit["status"], "passed", audit)
        self.assertEqual(audit["optimizer_calls"], 1)
        self.assertEqual(audit["roles"], list(runner.ROLES))

    def test_nonparameter_optimizer_and_truth_are_rejected(self):
        public = self._review()
        lines = self._events()
        lines.insert(-1, event({"id": "6", "type": "command_execution",
                                "command": "cat ground-truth.json"}))
        lines.insert(-1, event({"id": "7", "type": "command_execution",
                                "command": "python -m smart_car_studio.cli optimize /tmp/public"}))
        audit = runner.audit_events(lines, public)
        self.assertEqual(audit["status"], "unverified_or_failed")
        self.assertTrue(any("隐藏真值" in issue for issue in audit["issues"]))
        self.assertTrue(any("绕过" in issue for issue in audit["issues"]))

    def test_missing_event_evidence_fails_closed(self):
        public = self._review("parameter")
        lines = self._events(parameter=True)
        lines.remove(next(line for line in lines if '"agent_type": "trajectory_analyst"' in line))
        lines.append("not-json")
        audit = runner.audit_events(lines, public)
        self.assertEqual(audit["status"], "unverified_or_failed")
        self.assertTrue(any("顺序" in issue for issue in audit["issues"]))
        self.assertTrue(any("JSONL" in issue for issue in audit["issues"]))

    def test_blocked_gate_has_no_roles_or_optimizer(self):
        public = self.root / "blocked"
        public.mkdir()
        (public / "codex-summary.json").write_text('{"status": "data_blocked"}')
        lines = [json.dumps({"type": "thread.started", "thread_id": "fresh-1"}),
                 event({"id": "h", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-handoff /tmp/public trajectory",
                        "aggregated_output": '{"status": "blocked"}'}),
                 event({"id": "s", "type": "command_execution",
                        "command": "python -m smart_car_studio.cli codex-summary /tmp/public"}),
                 json.dumps({"type": "turn.completed"})]
        self.assertEqual(runner.audit_events(lines, public)["status"], "passed")
        lines.insert(-1, call(runner.ROLES[0], 9))
        self.assertEqual(runner.audit_events(lines, public)["status"], "unverified_or_failed")

    def test_final_summary_must_agree_with_review(self):
        public = self._review()
        (public / "codex-summary.json").write_text('{"status": "模型分析未完成"}')
        audit = runner.audit_events(self._events(), public)
        self.assertEqual(audit["status"], "unverified_or_failed")
        self.assertTrue(any("最终摘要状态" in issue for issue in audit["issues"]))

    def test_started_and_completed_tool_events_share_output(self):
        lines = [json.dumps({"type": "thread.started", "thread_id": "fresh-1"}),
                 event({"id": "h", "type": "command_execution",
                        "command": "codex-handoff /tmp/public trajectory"}, "item.started"),
                 event({"id": "h", "type": "command_execution",
                        "aggregated_output": '{"status": "blocked"}'})]
        self.assertEqual(runner.parse_events(lines)["calls"][0]["output"], '{"status": "blocked"}')

    def test_real_spawn_event_uses_stage_material_filename(self):
        lines = [
            json.dumps({"type": "thread.started", "thread_id": "fresh-1"}),
            event({
                "id": "role-1", "type": "collab_tool_call", "tool": "spawn_agent",
                "prompt": "只读 /tmp/public/trajectory-material.json 这一份本层 material",
            }),
            json.dumps({"type": "turn.completed"}),
        ]
        parsed = runner.parse_events(lines)
        self.assertEqual([item["role"] for item in parsed["calls"]], ["trajectory_analyst"])

    def test_real_spawn_event_uses_handoff_material_phrase(self):
        lines = [json.dumps({"type": "thread.started", "thread_id": "fresh-1"})]
        lines.extend(
            event({"id": str(index), "type": "collab_tool_call", "tool": "spawn_agent",
                   "prompt": f"仅依据以下 {stage} handoff.material 分析，不读其他文件"})
            for index, stage in enumerate(("trajectory", "control", "safety"))
        )
        lines.append(json.dumps({"type": "turn.completed"}))
        self.assertEqual(
            [item["role"] for item in runner.parse_events(lines)["calls"]],
            ["trajectory_analyst", "control_diagnostician", "safety_reviewer"],
        )

    def test_negative_glob_does_not_count_as_truth_read(self):
        lines = [
            json.dumps({"type": "thread.started", "thread_id": "fresh-1"}),
            event({"id": "exclude", "type": "command_execution",
                   "command": "rg --files -g '!ground-truth.json' -g '!marker-ground-truth.csv' /tmp/public"}),
            json.dumps({"type": "turn.completed"}),
        ]
        self.assertFalse(runner.parse_events(lines)["issues"])
        lines[1] = event({"id": "nested-exclude", "type": "command_execution",
                          "command": "rg --files -g '!**/ground-truth.json' -g '!**/marker-ground-truth.csv' ."})
        self.assertFalse(runner.parse_events(lines)["issues"])
        lines[1] = event({"id": "read", "type": "command_execution",
                          "command": "cat /tmp/public/ground-truth.json"})
        self.assertTrue(any("隐藏真值" in issue for issue in runner.parse_events(lines)["issues"]))

    def test_negative_find_exclusion_is_not_a_truth_read(self):
        prefix = [json.dumps({"type": "thread.started", "thread_id": "fresh-1"})]
        exclusion = "/bin/zsh -lc 'find /tmp/public -type f ! -name '\\''ground-truth.json'\\'' ! -name '\\''marker-ground-truth.csv'\\'' -print'"
        lines = prefix + [event({"id": "exclude", "type": "command_execution",
                                 "command": exclusion}), json.dumps({"type": "turn.completed"})]
        self.assertFalse(runner.parse_events(lines)["issues"])
        lines[1] = event({"id": "read", "type": "command_execution",
                          "command": "find /tmp/public -name ground-truth.json -exec cat {} \\;"})
        self.assertTrue(any("隐藏真值" in issue for issue in runner.parse_events(lines)["issues"]))

    def test_dry_run_does_not_start_codex_or_change_source(self):
        output = self.root / "output"
        before = (self.source / "manifest.json").read_bytes()
        with patch.object(runner, "run_case", side_effect=AssertionError("paid call")):
            self.assertEqual(runner.main(["--case", str(self.source), "--output", str(output)]), 0)
        self.assertEqual(before, (self.source / "manifest.json").read_bytes())
        self.assertEqual(json.loads((output / "index.json").read_text())["mode"], "dry-run")
        with self.assertRaises(SystemExit):
            runner.main(["--case", str(self.source), "--output", str(output)])

    def test_nonzero_exit_archives(self):
        public = self._review()
        archive = self.root / "archive"
        archive.mkdir()
        with patch.object(runner, "REPO", self.root), patch.object(runner, "_workspace_fingerprint", return_value={}):
            result = runner.run_case(public, archive, 0.05, executable="/bin/sh")
        # /bin/sh rejects codex arguments immediately; still archives nonzero exit.
        self.assertNotEqual(result["exit_code"], 0)
        self.assertTrue((archive / "events.jsonl").exists())
        self.assertTrue((archive / "result.json").exists())
        self.assertIn("duration_s", result)

    def test_timeout_archives_and_terminates_process_group(self):
        public = self._review()
        archive = self.root / "slow-archive"
        archive.mkdir()
        class SlowProcess:
            pid = 12345
            returncode = None
            def __init__(self):
                self.calls = 0
            def communicate(self, input=None, timeout=None):
                self.calls += 1
                if self.calls == 1:
                    raise subprocess.TimeoutExpired("codex", timeout)
                self.returncode = -15
            def poll(self):
                return self.returncode

        with patch.object(runner.subprocess, "Popen", return_value=SlowProcess()), \
             patch.object(runner, "_workspace_fingerprint", return_value={}), \
             patch.object(runner.os, "killpg") as kill:
            result = runner.run_case(public, archive, 0.01)
        kill.assert_called_once_with(12345, runner.signal.SIGTERM)
        self.assertEqual(result["state"], "timeout")
        self.assertEqual(result["exit_code"], -15)
        self.assertEqual(result["audit"]["status"], "unverified_or_failed")

    def test_execute_preserves_dirty_worktree_and_uses_mock_runner(self):
        output = self.root / "paid"
        with patch.object(runner, "run_case", return_value={
            "state": "exited", "exit_code": 0, "audit": {"status": "passed"},
        }) as mocked:
            self.assertEqual(runner.main([
                "--case", str(self.source), "--output", str(output), "--execute",
            ]), 0)
        mocked.assert_called_once()
        self.assertTrue(output.exists())


if __name__ == "__main__":
    unittest.main()
