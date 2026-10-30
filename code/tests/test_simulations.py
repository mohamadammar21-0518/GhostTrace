from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from simulations import run_control_simulations


class SimulationTests(unittest.TestCase):
    def test_restore_and_reidentification_controls_pass(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-simulations-", dir=REPO_ROOT) as temporary:
            root = Path(temporary)
            output = root / "output.csv"
            output.write_text("case_id,deletion_status,steps_json\n", encoding="utf-8")
            plan = root / "plan.json"
            steps = [
                {"step_no": 1, "operation": "REPORT_RESTORE_RISK", "resource_id": "backup_1", "depends_on": [], "execution_operator": "A"},
                {"step_no": 2, "operation": "BLOCK_RESTORE", "resource_id": "backup_1", "depends_on": [1], "execution_operator": "B"},
                {"step_no": 3, "operation": "VERIFY_RESTORE_BLOCKED", "resource_id": "backup_1", "depends_on": [2], "execution_operator": "C"},
                {"step_no": 4, "operation": "ANONYMIZE_RECORD", "resource_id": "analytics_1", "depends_on": [], "execution_operator": "D"},
                {"step_no": 5, "operation": "VERIFY_RECORD_ANONYMIZED", "resource_id": "analytics_1", "depends_on": [4], "execution_operator": "E"},
            ]
            plan.write_text(json.dumps({"source": {"sha256": hashlib.sha256(output.read_bytes()).hexdigest()}, "cases": [{"case_id": "case_1", "operational_steps": steps}]}), encoding="utf-8")
            result = run_control_simulations(output, plan, root / "report.md")
            self.assertTrue(result["passed"])
            self.assertEqual(1, result["restore_scenarios"])
            self.assertEqual(1, result["reidentification_scenarios"])


if __name__ == "__main__":
    unittest.main()
