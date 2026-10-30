from __future__ import annotations

import hashlib
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient
from sqlalchemy import select
from service.app import create_app
from service.connectors import MemoryConnector
from service.contracts import Contracts
from service.database import contracts, database, events, initialize, jobs
from service.models import ContractInput, intent_triage


class ContractServiceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix=".test-contract-", dir=Path(__file__).resolve().parents[2])
        self.engine = database("sqlite:///" + str(Path(self.temporary.name) / "service.db"))
        initialize(self.engine)
        self.connector = MemoryConnector()
        self.connector.records[("alpha", "subject1", "r1")] = {"email": "fictional@example.test"}
        self.service = Contracts(self.engine, b"unit-test-only-key-never-deploy-0000", {"db": self.connector}, execution_enabled=True)
        self.principals = [dict(token_sha256=hashlib.sha256((role + tenant).encode()).hexdigest(),
                                tenant=tenant, actor=role, role=role)
                           for tenant in ("alpha", "beta") for role in ("requester", "reviewer", "operator", "verifier", "viewer")]
        self.client = TestClient(create_app(self.service, self.principals))
        self.payload = dict(subject_ref="subject1", request_text="Delete my account", policy_version="v1",
                            authorization_ref="ticket-001", targets=[dict(connector="db", resource="r1", treatment="DELETE")])

    def tearDown(self):
        self.client.close()
        self.engine.dispose()
        self.temporary.cleanup()

    def headers(self, role="requester", tenant="alpha", key="request-1"):
        return {"Authorization": "Bearer " + role + tenant, "Idempotency-Key": key}

    def create(self):
        response = self.client.post("/v1/contracts", json=self.payload, headers=self.headers())
        self.assertEqual(201, response.status_code, response.text)
        return response.json()

    def approve_execute(self, row):
        response = self.client.post(f"/v1/contracts/{row['id']}/approve", headers=self.headers("reviewer"),
                                    json={"plan_digest": row["plan_digest"], "authorization_confirmed": True})
        self.assertEqual(200, response.status_code, response.text)
        response = self.client.post(f"/v1/contracts/{row['id']}/execute", headers=self.headers("operator"))
        self.assertEqual(202, response.status_code, response.text)
        self.assertTrue(self.service.run_one())
        return response.json()

    def test_complete_restore_reopen_requires_new_approval(self):
        row = self.create()
        self.approve_execute(row)
        self.assertEqual("AWAITING_VERIFICATION", self.service.get("alpha", row["id"])["status"])
        response = self.client.post(f"/v1/contracts/{row['id']}/verify", headers=self.headers("verifier"))
        self.assertEqual(202, response.status_code)
        self.service.run_one()
        self.assertEqual("COMPLETE", self.service.get("alpha", row["id"])["status"])
        self.connector.records[("alpha", "subject1", "r1")] = {"email": "restored@example.test"}
        response = self.client.post("/v1/events/restore", headers=self.headers("operator"),
                                    json={"connector": "db", "event_id": "restore-1"})
        self.assertEqual(1, len(response.json()["jobs"]))
        self.service.run_one()
        self.assertEqual("REOPENED", self.service.get("alpha", row["id"])["status"])
        denied = self.client.post(f"/v1/contracts/{row['id']}/execute", headers=self.headers("operator", key="new"))
        self.assertEqual(409, denied.status_code)
        self.assertTrue(self.service.verify_log("alpha", row["id"])["valid"])

    def test_auth_roles_tenant_isolation(self):
        row = self.create()
        path = f"/v1/contracts/{row['id']}"
        self.assertEqual(401, self.client.get(path).status_code)
        self.assertEqual(404, self.client.get(path, headers=self.headers(tenant="beta")).status_code)
        self.assertEqual(403, self.client.post(path + "/execute", headers=self.headers("viewer")).status_code)

    def test_stale_approval_and_execution_disabled(self):
        row = self.create()
        response = self.client.post(f"/v1/contracts/{row['id']}/approve", headers=self.headers("reviewer"),
                                    json={"plan_digest": "0" * 64, "authorization_confirmed": True})
        self.assertEqual(409, response.status_code)
        self.service.execution_enabled = False
        response = self.client.post(f"/v1/contracts/{row['id']}/execute", headers=self.headers("operator"))
        self.assertEqual(409, response.status_code)
        self.assertIn(("alpha", "subject1", "r1"), self.connector.records)

    def test_execution_idempotency(self):
        row = self.create()
        job = self.approve_execute(row)
        again = self.client.post(f"/v1/contracts/{row['id']}/execute", headers=self.headers("operator"))
        self.assertEqual(job["id"], again.json()["id"])
        with self.engine.connect() as connection:
            self.assertEqual(1, len(connection.execute(select(jobs)).all()))

    def test_event_tampering_detected(self):
        row = self.create()
        with self.engine.begin() as connection:
            connection.execute(events.update().values(payload={"tampered": True}))
        self.assertFalse(self.service.verify_log("alpha", row["id"])["valid"])

    def test_restart_and_expired_lease_recovery(self):
        row = self.create()
        self.client.post(f"/v1/contracts/{row['id']}/approve", headers=self.headers("reviewer"),
                         json={"plan_digest": row["plan_digest"], "authorization_confirmed": True})
        self.client.post(f"/v1/contracts/{row['id']}/execute", headers=self.headers("operator"))
        claimed = self.service.claim()
        with self.engine.begin() as connection:
            connection.execute(jobs.update().where(jobs.c.id == claimed["id"]).values(lease_until=time.time() - 1))
        restarted = Contracts(self.engine, self.service.key, {"db": self.connector}, execution_enabled=True)
        self.assertTrue(restarted.run_one())
        self.assertEqual("AWAITING_VERIFICATION", restarted.get("alpha", row["id"])["status"])

    def test_unknown_intent_requires_review(self):
        self.assertEqual("REVIEW_REQUIRED", intent_triage("I need some help with my subscription"))
        self.payload["request_text"] = "I need some help with my subscription"
        self.assertEqual("REVIEW_REQUIRED", self.create()["status"])

    def test_cycle_or_forward_dependency_rejected(self):
        self.payload["targets"][0]["depends_on"] = [0]
        response = self.client.post("/v1/contracts", json=self.payload, headers=self.headers())
        self.assertEqual(422, response.status_code)

    def test_redaction_keeps_record_and_retention_does_not_delete(self):
        self.payload["targets"][0].update(treatment="REDACT", fields=["email"])
        row = self.create()
        self.approve_execute(row)
        self.assertEqual({"email": None}, self.connector.records[("alpha", "subject1", "r1")])

    def test_third_worker_crash_is_terminal(self):
        row = self.create()
        self.approve_execute(row)
        with self.engine.begin() as connection:
            connection.execute(jobs.update().values(status="RUNNING", attempts=3, lease_until=time.time() - 1))
        self.assertIsNone(self.service.claim())
        self.assertEqual("FAILED", self.service.get("alpha", row["id"])["status"])


if __name__ == "__main__":
    unittest.main()
