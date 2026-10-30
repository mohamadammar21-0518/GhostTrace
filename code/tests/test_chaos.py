from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from chaos import build_privacy_chaos_campaign


class PrivacyChaosTests(unittest.TestCase):
    def _plan(self, include_verification=True):
        steps = [{
            "step_no": 1, "operation": "DELETE_RECORD", "system_id": "db", "resource_id": "r1",
            "execution_operator": "Owner", "depends_on": [],
        }]
        if include_verification:
            steps.append({
                "step_no": 2, "operation": "VERIFY_RECORD_ABSENT", "system_id": "db", "resource_id": "r1",
                "execution_operator": "Independent Audit", "depends_on": [1],
            })
        return {"source": {"sha256": "abc"}, "cases": [{"case_id": "case_1", "operational_steps": steps}]}

    def test_complete_control_chain_survives_injection(self):
        result = build_privacy_chaos_campaign(self._plan())
        self.assertEqual(1, result["summary"]["passed"])
        self.assertEqual(100.0, result["summary"]["resilience_score"])

    def test_missing_verification_fails_injection(self):
        result = build_privacy_chaos_campaign(self._plan(False))
        self.assertEqual(1, result["summary"]["failed"])
        self.assertFalse(result["scenarios"][0]["controls"]["verification_present"])

    def test_ids_are_deterministic(self):
        first = build_privacy_chaos_campaign(self._plan())
        second = build_privacy_chaos_campaign(self._plan())
        self.assertEqual(first["scenarios"][0]["scenario_id"], second["scenarios"][0]["scenario_id"])


if __name__ == "__main__":
    unittest.main()
