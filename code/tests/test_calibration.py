from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from calibration import compare_predictions


def row(status: str, steps: list[dict]) -> dict[str, str]:
    return {"deletion_status": status, "steps_json": json.dumps(steps)}


def step(operation: str) -> dict:
    return {
        "step_no": 1,
        "phase": "VERIFICATION",
        "system_id": "account_service",
        "resource_id": "account_1",
        "operation": operation,
        "state": "ABSENT",
        "evidence_id": "evidence_1",
    }


class CalibrationTests(unittest.TestCase):
    def test_compare_predictions_reports_exact_and_missing_steps(self) -> None:
        expected = {
            "case_1": row("COMPLETE", [step("VERIFY_RECORD_ABSENT")]),
            "case_2": row("NOT_APPLICABLE", []),
        }
        actual = {
            "case_1": row("COMPLETE", []),
            "case_2": row("NOT_APPLICABLE", []),
        }
        metrics = compare_predictions(expected, actual)
        self.assertEqual(2, metrics["status_correct"])
        self.assertEqual(1, metrics["exact_rows"])
        self.assertEqual(1, metrics["mismatches"][0]["missing_steps"])


if __name__ == "__main__":
    unittest.main()
