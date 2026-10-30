from __future__ import annotations

import hmac
import time
import uuid

from sqlalchemy import and_, or_, select
from sqlalchemy.exc import IntegrityError

from .connectors import complies
from .database import Conflict, append_event, contracts, events, jobs, scoped, sign_event
from .models import ContractInput, Target, digest, intent_triage


class Contracts:
    def __init__(self, engine, signing_key: bytes, connectors, interval=3600, execution_enabled=False):
        if len(signing_key) < 32:
            raise ValueError("A signing key of at least 32 bytes is required")
        self.engine = engine
        self.key = signing_key
        self.connectors = connectors
        self.interval = max(60, interval)
        self.execution_enabled = execution_enabled

    def get(self, tenant, identifier):
        with self.engine.connect() as connection:
            return scoped(connection, tenant, identifier)

    def create(self, principal, payload: ContractInput):
        if any(t.connector not in self.connectors for t in payload.targets):
            raise ValueError("Unknown connector")
        identifier = str(uuid.uuid4())
        plan = payload.model_dump()
        triage = intent_triage(payload.request_text)
        with self.engine.begin() as connection:
            connection.execute(contracts.insert().values(
                id=identifier, tenant=principal.tenant, creator=principal.actor,
                status="REVIEW_REQUIRED", version=0, plan=plan, plan_digest=digest(plan),
                created_at=time.time(), head="",
            ))
            row = scoped(connection, principal.tenant, identifier)
            append_event(connection, row, self.key, "CREATED", principal.actor, {"intent_triage": triage, "plan_digest": digest(plan)})
        return self.get(principal.tenant, identifier)

    def approve(self, principal, identifier, plan_digest):
        with self.engine.begin() as connection:
            row = scoped(connection, principal.tenant, identifier)
            if row["creator"] == principal.actor:
                raise Conflict("Creator cannot approve their own contract")
            if row["status"] not in {"REVIEW_REQUIRED", "REOPENED", "FAILED"}:
                raise Conflict("Contract is not awaiting approval")
            if not hmac.compare_digest(row["plan_digest"], plan_digest):
                raise Conflict("Approval does not match the immutable plan")
            append_event(connection, row, self.key, "APPROVED", principal.actor, {"plan_digest": plan_digest, "authorization_confirmed": True})
            connection.execute(contracts.update().where(contracts.c.id == identifier).values(
                approver=principal.actor, executor=None, status="APPROVED", next_check=None,
            ))
        return self.get(principal.tenant, identifier)

    def _enqueue(self, connection, row, actor, kind, event_id):
        dedupe = digest([row["tenant"], row["id"], kind, event_id])
        existing = connection.execute(select(jobs).where(jobs.c.dedupe == dedupe)).mappings().first()
        if existing:
            return dict(existing)
        identifier = str(uuid.uuid4())
        data = dict(id=identifier, tenant=row["tenant"], contract_id=row["id"], kind=kind,
                    actor=actor, status="QUEUED", attempts=0, available_at=time.time(), dedupe=dedupe)
        connection.execute(jobs.insert().values(**data))
        return data

    def enqueue(self, principal, identifier, kind, request_id):
        if kind not in {"EXECUTE", "VERIFY"}:
            raise ValueError("Unsupported job kind")
        with self.engine.begin() as connection:
            row = scoped(connection, principal.tenant, identifier)
            # Idempotent replay precedes state checks; the original accepted operation is returned.
            existing = connection.execute(select(jobs).where(
                jobs.c.dedupe == digest([row["tenant"], row["id"], kind, request_id])
            )).mappings().first()
            if existing:
                if existing["actor"] != principal.actor:
                    raise Conflict("Idempotency key belongs to a different actor")
                return dict(existing)
            if kind == "EXECUTE":
                if not self.execution_enabled:
                    raise Conflict("Execution is disabled in service configuration")
                if row["status"] != "APPROVED":
                    raise Conflict("Execution requires fresh approval")
                if principal.actor in {row["approver"], row["creator"]}:
                    raise Conflict("Executor must differ from creator and approver")
                status = "EXECUTING"
            else:
                if row["status"] not in {"AWAITING_VERIFICATION", "COMPLETE", "REOPENED"}:
                    raise Conflict("Verification is not allowed in the current state")
                if principal.actor in {row["executor"], row["approver"], row["creator"]}:
                    raise Conflict("Verification must be independently requested")
                status = row["status"]
            append_event(connection, row, self.key, kind + "_QUEUED", principal.actor)
            values = {"status": status}
            if kind == "EXECUTE":
                values["executor"] = principal.actor
            connection.execute(contracts.update().where(contracts.c.id == identifier).values(**values))
            return self._enqueue(connection, row, principal.actor, kind, request_id)

    def restore_event(self, principal, connector, event_id):
        if connector not in self.connectors:
            raise ValueError("Unknown connector")
        with self.engine.begin() as connection:
            rows = connection.execute(select(contracts).where(
                contracts.c.tenant == principal.tenant, contracts.c.status == "COMPLETE"
            )).mappings().all()
            return [self._enqueue(connection, row, "system:restore", "VERIFY", "restore:" + event_id)
                    for row in rows if any(t["connector"] == connector for t in row["plan"]["targets"])]

    def schedule_due(self):
        with self.engine.begin() as connection:
            rows = connection.execute(select(contracts).where(
                contracts.c.status == "COMPLETE", contracts.c.next_check <= time.time()
            ).limit(100)).mappings().all()
            for row in rows:
                # Multiple schedulers use a shared deterministic dedupe key.
                self._enqueue(connection, row, "system:scheduler", "VERIFY", "scheduled:" + str(row["next_check"]))

    def verify_log(self, tenant, identifier):
        with self.engine.connect() as connection:
            row = scoped(connection, tenant, identifier)
            entries = connection.execute(select(events).where(
                events.c.tenant == tenant, events.c.contract_id == identifier
            ).order_by(events.c.sequence)).mappings().all()
        previous = ""
        for sequence, entry in enumerate(entries, 1):
            if entry["sequence"] != sequence or entry["previous"] != previous:
                return {"valid": False, "head": row["head"]}
            if not hmac.compare_digest(entry["signature"], sign_event(self.key, previous, entry["payload"])):
                return {"valid": False, "head": row["head"]}
            previous = entry["signature"]
        return {"valid": hmac.compare_digest(previous, row["head"]) and len(entries) == row["version"],
                "head": row["head"], "event_count": len(entries)}

    def claim(self):
        now = time.time()
        eligible = or_(and_(jobs.c.status == "QUEUED", jobs.c.available_at <= now),
                       and_(jobs.c.status == "RUNNING", jobs.c.lease_until < now))
        with self.engine.begin() as connection:
            exhausted = connection.execute(select(jobs).where(
                jobs.c.status == "RUNNING", jobs.c.lease_until < now, jobs.c.attempts >= 3
            )).mappings().all()
            for expired in exhausted:
                changed = connection.execute(jobs.update().where(
                    jobs.c.id == expired["id"], jobs.c.status == "RUNNING", jobs.c.lease_until < now
                ).values(status="FAILED", error_code="LeaseExhausted"))
                if changed.rowcount:
                    current = scoped(connection, expired["tenant"], expired["contract_id"])
                    append_event(connection, current, self.key, "JOB_FAILED", "system:recovery", {"error_code": "LeaseExhausted"})
                    connection.execute(contracts.update().where(contracts.c.id == current["id"]).values(status="FAILED", next_check=None))
            query = select(jobs).where(eligible, jobs.c.attempts < 3).order_by(jobs.c.available_at).limit(1)
            if self.engine.dialect.name == "postgresql":
                query = query.with_for_update(skip_locked=True)
            row = connection.execute(query).mappings().first()
            if not row:
                return None
            token = str(uuid.uuid4())
            updated = connection.execute(jobs.update().where(jobs.c.id == row["id"], eligible).values(
                status="RUNNING", lease_until=now + 300, lease_token=token, attempts=row["attempts"] + 1,
            ))
            return {**row, "lease_token": token, "attempts": row["attempts"] + 1} if updated.rowcount == 1 else None

    def run_one(self):
        job = self.claim()
        if job is None:
            return False
        try:
            row = self.get(job["tenant"], job["contract_id"])
            if not self.verify_log(row["tenant"], row["id"])["valid"] or digest(row["plan"]) != row["plan_digest"]:
                raise Conflict("Contract integrity failed")
            if job["kind"] == "EXECUTE" and (not self.execution_enabled or row["status"] != "EXECUTING"):
                raise Conflict("Execution no longer authorized")
            if job["kind"] == "VERIFY" and row["status"] not in {"AWAITING_VERIFICATION", "COMPLETE", "REOPENED"}:
                raise Conflict("Verification no longer allowed")
            observations = []
            for data in row["plan"]["targets"]:
                with self.engine.begin() as connection:
                    renewed = connection.execute(jobs.update().where(
                        jobs.c.id == job["id"], jobs.c.lease_token == job["lease_token"], jobs.c.status == "RUNNING",
                        jobs.c.lease_until > time.time(),
                    ).values(lease_until=time.time() + 300))
                    if renewed.rowcount != 1:
                        raise Conflict("Worker lease lost")
                target = Target(**data)
                connector = self.connectors[target.connector]
                if job["kind"] == "EXECUTE":
                    if any(not observations[i]["compliant"] for i in target.depends_on):
                        raise Conflict("Dependency is not compliant")
                    connector.apply(row["tenant"], row["plan"]["subject_ref"], target)
                observed = connector.inspect(row["tenant"], row["plan"]["subject_ref"], target)
                observations.append({"connector": target.connector, "resource": target.resource,
                                     "observation": observed, "compliant": complies(observed, target)})
            ok = all(item["compliant"] for item in observations)
            with self.engine.begin() as connection:
                claimed = connection.execute(jobs.update().where(
                    jobs.c.id == job["id"], jobs.c.lease_token == job["lease_token"], jobs.c.status == "RUNNING",
                    jobs.c.lease_until > time.time(),
                ).values(status="SUCCEEDED", lease_until=None))
                if claimed.rowcount != 1:
                    raise Conflict("Worker lease superseded")
                current = scoped(connection, row["tenant"], row["id"])
                if current["version"] != row["version"]:
                    raise Conflict("Contract changed during connector work")
                if job["kind"] == "EXECUTE":
                    status = "AWAITING_VERIFICATION" if ok else "REOPENED"
                else:
                    status = "COMPLETE" if ok else "REOPENED"
                append_event(connection, current, self.key, status, job["actor"], {"observations": observations})
                connection.execute(contracts.update().where(contracts.c.id == row["id"]).values(
                    status=status, last_check=observations,
                    next_check=time.time() + self.interval if status == "COMPLETE" else None,
                ))
        except Exception as exc:
            # Never persist provider error strings, SQL text, object content or credentials.
            with self.engine.begin() as connection:
                changed = connection.execute(jobs.update().where(
                    jobs.c.id == job["id"], jobs.c.lease_token == job["lease_token"], jobs.c.status == "RUNNING"
                ).values(status="FAILED" if job["attempts"] >= 3 else "QUEUED", available_at=time.time() + 2 ** job["attempts"],
                         lease_until=None, error_code=type(exc).__name__))
                if changed.rowcount and job["attempts"] >= 3:
                    current = scoped(connection, job["tenant"], job["contract_id"])
                    append_event(connection, current, self.key, "JOB_FAILED", "system:worker", {"error_code": type(exc).__name__})
                    connection.execute(contracts.update().where(contracts.c.id == current["id"]).values(status="FAILED", next_check=None))
        return True
