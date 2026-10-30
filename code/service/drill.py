"""Executable synthetic recovery drills using the real contract state machine."""
import argparse
import json
import secrets
import tempfile
from pathlib import Path

from .connectors import MemoryConnector
from .contracts import Contracts
from .database import Conflict, database, initialize
from .models import ContractInput
from .security import Principal


def run_drills():
    results = []
    for treatment, fault in [("DELETE", "record_restored"), ("REDACT", "identifier_restored"),
                             ("RETAIN", "required_record_lost")]:
        with tempfile.TemporaryDirectory(prefix=".test-contract-drill-", dir=Path.cwd()) as directory:
            engine = database("sqlite:///" + str(Path(directory) / "state.db"))
            try:
                initialize(engine)
                adapter = MemoryConnector()
                subject = ("synthetic", "subject", "record")
                neighbor = ("other-tenant", "subject", "record")
                adapter.records[subject] = {"email": "synthetic@example.test"}
                adapter.records[neighbor] = {"email": "unrelated@example.test"}
                service = Contracts(engine, secrets.token_bytes(32), {"fixture": adapter}, execution_enabled=True)
                actors = {role: Principal("synthetic", role, role)
                          for role in ("requester", "reviewer", "operator", "verifier")}
                row = service.create(actors["requester"], ContractInput(
                    subject_ref="subject", request_text="Delete my account", policy_version="synthetic-v1",
                    authorization_ref="drill", targets=[dict(connector="fixture", resource="record",
                        treatment=treatment, fields=["email"] if treatment == "REDACT" else [])]))
                identifier = row["id"]
                service.approve(actors["reviewer"], identifier, row["plan_digest"])
                service.enqueue(actors["operator"], identifier, "EXECUTE", "initial")
                service.run_one()
                service.enqueue(actors["verifier"], identifier, "VERIFY", "initial")
                service.run_one()
                before = service.get("synthetic", identifier)["status"]
                if treatment == "RETAIN":
                    adapter.records.pop(subject)
                else:
                    adapter.records[subject] = {"email": "restored@example.test"}
                injected = dict(adapter.records.get(subject, {}))
                service.restore_event(actors["operator"], "fixture", "fault-injected")
                service.run_one()
                after = service.get("synthetic", identifier)["status"]
                blocked = False
                try:
                    service.enqueue(actors["operator"], identifier, "EXECUTE", "without-reapproval")
                except Conflict:
                    blocked = True
                checks = dict(completed_before_fault=before == "COMPLETE", detected=after == "REOPENED",
                    fresh_approval_required=blocked, verification_did_not_mutate=dict(adapter.records.get(subject, {})) == injected,
                    unrelated_tenant_preserved=adapter.records[neighbor] == {"email": "unrelated@example.test"},
                    audit_integrity=service.verify_log("synthetic", identifier)["valid"])
                results.append(dict(fault=fault, treatment=treatment, checks=checks, passed=all(checks.values())))
            finally:
                engine.dispose()
    return dict(schema_version="ghosttrace.executable-drills.v1", environment="temporary SQLite and synthetic memory connector",
                scenario_count=len(results), passed=sum(r["passed"] for r in results), scenarios=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    result = run_drills()
    serialized = json.dumps(result, indent=2) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(serialized, encoding="utf-8")
    print(serialized)
    if result["passed"] != result["scenario_count"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
