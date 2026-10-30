from __future__ import annotations

import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from validation import validate_output


class StrictValidationTests(unittest.TestCase):
    def _validate(self, steps: list[dict], status: str = "INCOMPLETE") -> list[str]:
        with tempfile.TemporaryDirectory(prefix=".test-validation-", dir=REPO_ROOT) as temporary:
            root = Path(temporary)
            dataset = root / "dataset"
            dataset.mkdir()
            (dataset / "evidence_files.csv").write_text(
                "file_id,file_path,origin,captured_at\nevidence_1,x,text,2026-01-01T00:00:00Z\n",
                encoding="utf-8",
            )
            (dataset / "system_activity.csv").write_text("activity_id\n", encoding="utf-8")
            (dataset / "user_audit_log.csv").write_text("audit_id\n", encoding="utf-8")
            requests = dataset / "requests.csv"
            requests.write_text("case_id\ncase_1\n", encoding="utf-8")
            output = root / "output.csv"
            with output.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=["case_id", "deletion_status", "steps_json"])
                writer.writeheader()
                writer.writerow({"case_id": "case_1", "deletion_status": status, "steps_json": json.dumps(steps)})
            return validate_output(output, requests, dataset)

    @staticmethod
    def _step(number: int, phase: str, operation: str, state: str) -> dict:
        return {
            "step_no": number,
            "phase": phase,
            "system_id": "account_service",
            "resource_id": "account_1",
            "operation": operation,
            "state": state,
            "evidence_id": "evidence_1" if phase == "FINDING" else "",
        }

    def test_rejects_wrong_operation_state(self) -> None:
        problems = self._validate([
            self._step(1, "FINDING", "DELETE_RECORD", "PRESENT")
        ])
        self.assertTrue(any("invalid operation" in problem for problem in problems))

    def test_rejects_wrong_phase_order(self) -> None:
        problems = self._validate([
            self._step(1, "VERIFICATION", "VERIFY_RECORD_ABSENT", "ABSENT"),
            self._step(2, "FINDING", "REPORT_REMAINING_RECORD", "PRESENT"),
        ])
        self.assertTrue(any("phases are not ordered" in problem for problem in problems))


if __name__ == "__main__":
    unittest.main()
