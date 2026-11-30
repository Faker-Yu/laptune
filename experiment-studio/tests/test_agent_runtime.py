from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

from smart_car_studio.agent_runtime import (  # noqa: E402
    audit_agent_session,
    run_agent_for_directory,
)


class AgentRuntimeTests(unittest.TestCase):
    def test_three_layer_runtime_hides_later_inputs(self):
        run_dir = ROOT / "examples" / "run-0001"
        session = run_agent_for_directory(run_dir)
        self.assertEqual([item["stage"] for item in session["stages"]], [
            "trajectory", "sensor_control", "decision",
        ])
        first = session["stages"][0]
        self.assertNotIn("telemetry.csv", first["allowed_inputs"])
        self.assertNotIn("optimizer_result", first["allowed_inputs"])
        self.assertFalse(session["ground_truth_access"])
        self.assertEqual(audit_agent_session(session), [])

    def test_bad_authority_is_rejected(self):
        run_dir = ROOT / "examples" / "run-0001"
        session = run_agent_for_directory(run_dir)
        session["authority"]["real_vehicle_action_allowed"] = True
        self.assertTrue(audit_agent_session(session))


if __name__ == "__main__":
    unittest.main()
