from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from workflow import AuthorizationError, RoleAuthorizer, WorkflowError, WorkflowStore


PLAN = {
    "cases": [{
        "case_id": "case_1",
        "operational_steps": [
            {"step_no": 1, "phase": "FINDING", "operation": "REPORT_REMAINING_RECORD", "execution_mode": "AUTOMATED_READ_ONLY", "depends_on": []},
            {"step_no": 2, "phase": "REMEDIATION", "operation": "DELETE_RECORD", "execution_mode": "HUMAN_APPROVAL_REQUIRED", "depends_on": [1]},
            {"step_no": 3, "phase": "VERIFICATION", "operation": "VERIFY_RECORD_ABSENT", "execution_mode": "AUTOMATED_WITH_REVIEW", "depends_on": [2]},
        ],
    }]
}


class WorkflowTests(unittest.TestCase):
    def test_signed_approval_execution_and_independent_verification(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-workflow-", dir=REPO_ROOT) as temporary:
            store = WorkflowStore(Path(temporary) / "state.db", "signing-secret")
            store.load_plan(PLAN)
            approved = store.apply("case_1", 2, "approve", "alice", "approver")
            self.assertEqual(64, len(approved["signature"]))
            store.apply("case_1", 2, "execute", "bob", "operator")
            with self.assertRaises(WorkflowError):
                store.apply("case_1", 3, "verify", "bob", "auditor")
            verified = store.apply("case_1", 3, "verify", "carol", "auditor")
            self.assertEqual("VERIFIED", verified["status"])
            self.assertEqual(1, store.summary()["VERIFIED"])

    def test_role_tokens_are_environment_backed(self) -> None:
        with patch.dict(os.environ, {"GHOSTOPS_APPROVER_TOKEN": "approval-token"}, clear=True):
            authorizer = RoleAuthorizer()
            self.assertEqual("approver", authorizer.require("Bearer approval-token", {"approver"}))
            with self.assertRaises(AuthorizationError):
                authorizer.require("Bearer wrong", {"approver"})


if __name__ == "__main__":
    unittest.main()
