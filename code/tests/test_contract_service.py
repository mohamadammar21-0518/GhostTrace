import hashlib
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select
from service.connectors import MemoryConnector
from service.contracts import Contracts
from service.coverage import inspect_coverage
from service.proposal import build_proposal
from service.database import Conflict, database, events, initialize, jobs
from service.models import ContractInput, intent_triage
from service.security import Principal, authenticate, require


class ContractServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix=".test-contract-", dir=Path(__file__).resolve().parents[2])
        self.url = "sqlite:///" + str(Path(self.temp.name) / "contracts.db")
        self.engine = database(self.url)
        initialize(self.engine)
        self.connector = MemoryConnector()
        self.connector.records[("alpha", "subject1", "r1")] = {"email": "fictional@example.test"}
        self.service = Contracts(self.engine, b"unit-test-only-key-never-deploy-0000", {"db": self.connector}, execution_enabled=True)
        self.requester = Principal("alpha", "requester", "requester")
        self.reviewer = Principal("alpha", "reviewer", "reviewer")
        self.operator = Principal("alpha", "operator", "operator")
        self.verifier = Principal("alpha", "verifier", "verifier")
        self.payload = dict(subject_ref="subject1", request_text="Delete my account", policy_version="v1",
                            authorization_ref="ticket-001", targets=[dict(connector="db", resource="r1", treatment="DELETE")])

    def tearDown(self):
        self.engine.dispose()
        self.temp.cleanup()

    def create(self):
        return self.service.create(self.requester, ContractInput(**self.payload))

    def execute(self, row):
        self.service.approve(self.reviewer, row["id"], row["plan_digest"])
        job = self.service.enqueue(self.operator, row["id"], "EXECUTE", "run1")
        self.assertTrue(self.service.run_one())
        return job

    def test_complete_restore_reopen(self):
        row = self.create()
        self.execute(row)
        self.assertEqual("AWAITING_VERIFICATION", self.service.get("alpha", row["id"])["status"])
        self.service.enqueue(self.verifier, row["id"], "VERIFY", "verify1")
        self.service.run_one()
        self.assertEqual("COMPLETE", self.service.get("alpha", row["id"])["status"])
        self.connector.records[("alpha", "subject1", "r1")] = {"email": "restored@example.test"}
        self.service.restore_event(self.operator, "db", "restore1")
        self.service.run_one()
        self.assertEqual("REOPENED", self.service.get("alpha", row["id"])["status"])
        with self.assertRaises(Conflict):
            self.service.enqueue(self.operator, row["id"], "EXECUTE", "new")
        self.assertTrue(self.service.verify_log("alpha", row["id"])["valid"])

    def test_coverage_failure_is_unverified_and_tenant_scoped(self):
        row = self.create()
        self.execute(row)
        self.service.connectors.clear()
        report = inspect_coverage(self.service, "alpha", row["id"])
        self.assertEqual("INCOMPLETE", report["verification_status"])
        self.assertEqual(0, report["observed_count"])
        self.assertFalse(report["discovery_complete"])
        with self.assertRaises(KeyError):
            inspect_coverage(self.service, "beta", row["id"])

    def test_coverage_detects_violation_without_changing_state(self):
        row = self.create()
        report = inspect_coverage(self.service, "alpha", row["id"])
        self.assertEqual("VIOLATIONS_FOUND", report["verification_status"])
        self.assertEqual("REVIEW_REQUIRED", self.service.get("alpha", row["id"])["status"])

    def test_proposal_retains_unsupported_controls_and_evidence(self):
        step = dict(system_id="backup", resource_id="b1", evidence_id="e1", step_no=1,
                    phase="FINDING", operation="REPORT_RESTORE_RISK")
        trace = dict(case_id="synthetic", decision="INCOMPLETE", output_steps=[step,
                     dict(step, phase="REMEDIATION", operation="BLOCK_RESTORE", evidence_id="", step_no=2)])
        proposal = build_proposal(trace)
        self.assertFalse(proposal["executable"])
        self.assertEqual(["e1"], proposal["targets"][0]["evidence_ids"])
        self.assertTrue(any("BLOCK_RESTORE" in b for b in proposal["blockers"]))

    def test_tenant_isolation(self):
        row = self.create()
        with self.assertRaises(KeyError):
            self.service.get("beta", row["id"])
        self.assertEqual([], self.service.restore_event(Principal("beta", "op", "operator"), "db", "restore1"))

    def test_authentication_and_roles(self):
        entries = [dict(token_sha256=hashlib.sha256(b"synthetic-token").hexdigest(), tenant="alpha", actor="r", role="viewer")]
        with self.assertRaises(HTTPException):
            authenticate(entries, None)
        with self.assertRaises(HTTPException):
            authenticate(entries, HTTPAuthorizationCredentials(scheme="Bearer", credentials="invalid"))
        principal = authenticate(entries, HTTPAuthorizationCredentials(scheme="Bearer", credentials="synthetic-token"))
        with self.assertRaises(HTTPException):
            require(principal, "operator")

    def test_approval_digest_and_separation(self):
        row = self.create()
        with self.assertRaises(Conflict):
            self.service.approve(self.reviewer, row["id"], "0" * 64)
        with self.assertRaises(Conflict):
            self.service.approve(self.requester, row["id"], row["plan_digest"])
        self.execute(row)
        with self.assertRaises(Conflict):
            self.service.enqueue(self.operator, row["id"], "VERIFY", "v")

    def test_execution_disabled(self):
        row = self.create()
        self.service.approve(self.reviewer, row["id"], row["plan_digest"])
        self.service.execution_enabled = False
        with self.assertRaises(Conflict):
            self.service.enqueue(self.operator, row["id"], "EXECUTE", "e")

    def test_execution_idempotent(self):
        row = self.create()
        job = self.execute(row)
        self.assertEqual(job["id"], self.service.enqueue(self.operator, row["id"], "EXECUTE", "run1")["id"])
        with self.engine.connect() as connection:
            self.assertEqual(1, len(connection.execute(select(jobs)).all()))

    def test_hmac_tamper_detection(self):
        row = self.create()
        with self.engine.begin() as connection:
            connection.execute(events.update().values(payload={"tampered": True}))
        self.assertFalse(self.service.verify_log("alpha", row["id"])["valid"])

    def test_restart_and_lease_recovery(self):
        row = self.create()
        self.service.approve(self.reviewer, row["id"], row["plan_digest"])
        self.service.enqueue(self.operator, row["id"], "EXECUTE", "e")
        job = self.service.claim()
        with self.engine.begin() as connection:
            connection.execute(jobs.update().where(jobs.c.id == job["id"]).values(lease_until=time.time() - 1))
        self.engine.dispose()
        self.engine = database(self.url)
        restarted = Contracts(self.engine, self.service.key, {"db": self.connector}, execution_enabled=True)
        restarted.run_one()
        self.assertEqual("AWAITING_VERIFICATION", restarted.get("alpha", row["id"])["status"])

    def test_final_worker_crash_deadletters_job(self):
        row = self.create()
        self.execute(row)
        with self.engine.begin() as connection:
            connection.execute(jobs.update().values(status="RUNNING", attempts=3, lease_until=time.time() - 1))
        self.assertIsNone(self.service.claim())
        self.assertEqual("FAILED", self.service.get("alpha", row["id"])["status"])

    def test_unknown_intent_and_dependencies(self):
        self.assertEqual("REVIEW_REQUIRED", intent_triage("Help with my subscription"))
        self.payload["targets"][0]["depends_on"] = [0]
        with self.assertRaises(ValueError):
            ContractInput(**self.payload)

    def test_redaction_preserves_record(self):
        self.payload["targets"][0].update(treatment="REDACT", fields=["email"])
        self.execute(self.create())
        self.assertEqual({"email": None}, self.connector.records[("alpha", "subject1", "r1")])

    def test_failed_provider_retries_without_error_secrets(self):
        row = self.create()
        self.service.approve(self.reviewer, row["id"], row["plan_digest"])
        self.service.enqueue(self.operator, row["id"], "EXECUTE", "e")
        def fail(*args):
            raise RuntimeError("sensitive provider details")
        self.connector.apply = fail
        self.service.run_one()
        with self.engine.connect() as connection:
            job = connection.execute(select(jobs)).mappings().first()
        self.assertEqual("QUEUED", job["status"])
        self.assertEqual("RuntimeError", job["error_code"])
