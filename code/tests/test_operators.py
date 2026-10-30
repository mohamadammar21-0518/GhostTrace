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

from operators import OPERATOR_POLICIES, build_case_operator_plan, validate_operator_plan, write_operator_plan


EXPECTED_OPERATIONS = {
    "REPORT_REMAINING_RECORD", "REPORT_EXPOSED_PII", "REPORT_ACTIVE_DATA_FLOW",
    "REPORT_RESTORE_RISK", "DISABLE_DATA_FLOW", "BLOCK_RESTORE", "DELETE_RECORD",
    "REDACT_RECORD", "ANONYMIZE_RECORD", "VERIFY_RECORD_ABSENT", "VERIFY_RECORD_PRESENT",
    "VERIFY_RECORD_REDACTED", "VERIFY_RECORD_ANONYMIZED", "VERIFY_DATA_FLOW_DISABLED",
    "VERIFY_RESTORE_BLOCKED",
}


def step(number: int, phase: str, operation: str, resource: str = "account_1") -> dict:
    return {
        "step_no": number,
        "phase": phase,
        "system_id": "account_service",
        "resource_id": resource,
        "operation": operation,
        "state": "PRESENT",
        "evidence_id": "evidence_1" if phase == "FINDING" else "",
    }


class OperatorPlanTests(unittest.TestCase):
    def test_every_allowed_operation_has_operator_policy(self) -> None:
        self.assertEqual(EXPECTED_OPERATIONS, set(OPERATOR_POLICIES))
        self.assertTrue(all(
            policy.execution_operator != policy.verification_operator
            for policy in OPERATOR_POLICIES.values()
        ))

    def test_dependency_graph_and_separation_of_duties(self) -> None:
        steps = [
            step(1, "FINDING", "REPORT_ACTIVE_DATA_FLOW", "data_flow_1"),
            step(2, "FINDING", "REPORT_REMAINING_RECORD"),
            step(3, "REMEDIATION", "DISABLE_DATA_FLOW", "data_flow_1"),
            step(4, "REMEDIATION", "DELETE_RECORD"),
            step(5, "VERIFICATION", "VERIFY_DATA_FLOW_DISABLED", "data_flow_1"),
            step(6, "VERIFICATION", "VERIFY_RECORD_ABSENT"),
        ]
        case = build_case_operator_plan("case_test", "INCOMPLETE", steps)
        operational = case["operational_steps"]
        self.assertEqual([1], operational[2]["depends_on"])
        self.assertEqual([2, 3], operational[3]["depends_on"])
        self.assertEqual([3], operational[4]["depends_on"])
        self.assertEqual([4], operational[5]["depends_on"])
        self.assertTrue(case["needs_human_approval"])
        self.assertTrue(all(
            item["execution_operator"] != item["verification_operator"]
            for item in operational
        ))

    def test_write_plan_preserves_strict_output(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-operators-", dir=REPO_ROOT) as temporary:
            folder = Path(temporary)
            source = folder / "output.csv"
            destination = folder / "operator_plan.json"
            record = step(1, "VERIFICATION", "VERIFY_RECORD_ABSENT")
            with source.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(
                    handle, fieldnames=["case_id", "deletion_status", "steps_json"]
                )
                writer.writeheader()
                writer.writerow({
                    "case_id": "case_test",
                    "deletion_status": "COMPLETE",
                    "steps_json": json.dumps([record], separators=(",", ":")),
                })
            before = source.read_bytes()
            plan = write_operator_plan(source, destination)
            self.assertEqual(before, source.read_bytes())
            self.assertEqual([], validate_operator_plan(plan))
            self.assertEqual(1, plan["summary"]["case_count"])
            self.assertEqual(1, plan["summary"]["operational_step_count"])
            self.assertTrue(destination.is_file())


if __name__ == "__main__":
    unittest.main()
