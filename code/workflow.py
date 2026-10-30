from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROLE_ENV = {
    "viewer": "GHOSTOPS_VIEWER_TOKEN",
    "operator": "GHOSTOPS_OPERATOR_TOKEN",
    "approver": "GHOSTOPS_APPROVER_TOKEN",
    "auditor": "GHOSTOPS_AUDITOR_TOKEN",
}


class AuthorizationError(PermissionError):
    pass


class WorkflowError(ValueError):
    pass


class RoleAuthorizer:
    def __init__(self) -> None:
        self.tokens = {
            role: os.getenv(variable, "")
            for role, variable in ROLE_ENV.items()
            if os.getenv(variable, "")
        }

    def authenticate(self, authorization: str | None) -> str | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        supplied = authorization.removeprefix("Bearer ").strip()
        for role, token in self.tokens.items():
            if hmac.compare_digest(supplied, token):
                return role
        return None

    def require(self, authorization: str | None, allowed: set[str]) -> str:
        role = self.authenticate(authorization)
        if role not in allowed:
            raise AuthorizationError(f"requires one of roles: {', '.join(sorted(allowed))}")
        return role


class WorkflowStore:
    def __init__(self, path: Path, signing_key: str = ""):
        self.path = path
        self.signing_key = signing_key
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS workflow_steps (
                    case_id TEXT NOT NULL,
                    step_no INTEGER NOT NULL,
                    phase TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    execution_mode TEXT NOT NULL,
                    dependencies_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    approved_by TEXT NOT NULL DEFAULT '',
                    executed_by TEXT NOT NULL DEFAULT '',
                    verified_by TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (case_id, step_no)
                );
                CREATE TABLE IF NOT EXISTS workflow_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id TEXT NOT NULL,
                    step_no INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    role TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    signature TEXT NOT NULL
                );
                """
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def load_plan(self, plan: dict[str, Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            for case in plan.get("cases", []):
                for step in case.get("operational_steps", []):
                    initial = "OBSERVED" if step["phase"] == "FINDING" else "PENDING"
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO workflow_steps
                        (case_id, step_no, phase, operation, execution_mode,
                         dependencies_json, status, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            case["case_id"], step["step_no"], step["phase"], step["operation"],
                            step["execution_mode"], json.dumps(step["depends_on"]), initial, now,
                        ),
                    )

    def _signature(self, payload: str) -> str:
        if not self.signing_key:
            raise WorkflowError("GHOSTOPS_SIGNING_KEY is required for workflow mutations")
        return hmac.new(self.signing_key.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def _dependencies_ready(self, connection: sqlite3.Connection, case_id: str, values: list[int]) -> bool:
        for step_no in values:
            row = connection.execute(
                "SELECT status FROM workflow_steps WHERE case_id=? AND step_no=?",
                (case_id, step_no),
            ).fetchone()
            if row is None or row["status"] not in {"OBSERVED", "EXECUTED", "VERIFIED"}:
                return False
        return True

    def apply(self, case_id: str, step_no: int, action: str, actor: str, role: str) -> dict[str, Any]:
        required_role = {"approve": "approver", "reject": "approver", "execute": "operator", "verify": "auditor"}.get(action)
        if required_role is None:
            raise WorkflowError(f"unsupported workflow action {action!r}")
        if role != required_role:
            raise AuthorizationError(f"{action} requires role {required_role}")
        if not actor.strip():
            raise WorkflowError("actor is required")

        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM workflow_steps WHERE case_id=? AND step_no=?",
                (case_id, step_no),
            ).fetchone()
            if row is None:
                raise WorkflowError("unknown case or step")
            dependencies = json.loads(row["dependencies_json"])
            if not self._dependencies_ready(connection, case_id, dependencies):
                raise WorkflowError("step dependencies are not complete")

            updates: dict[str, str]
            if action in {"approve", "reject"}:
                if row["execution_mode"] != "HUMAN_APPROVAL_REQUIRED":
                    raise WorkflowError("step does not require human approval")
                if row["status"] != "PENDING":
                    raise WorkflowError("only pending steps can be approved or rejected")
                updates = {"status": "APPROVED" if action == "approve" else "REJECTED", "approved_by": actor}
            elif action == "execute":
                if row["phase"] == "FINDING":
                    raise WorkflowError("finding steps are observations and cannot be executed")
                required_status = "APPROVED" if row["execution_mode"] == "HUMAN_APPROVAL_REQUIRED" else "PENDING"
                if row["status"] != required_status:
                    raise WorkflowError(f"step must be {required_status} before execution")
                updates = {"status": "EXECUTED", "executed_by": actor}
            else:
                verification_status = (
                    "APPROVED" if row["execution_mode"] == "HUMAN_APPROVAL_REQUIRED" else "PENDING"
                )
                if row["phase"] != "VERIFICATION" or row["status"] != verification_status:
                    raise WorkflowError(
                        f"verification step must be {verification_status} before verification"
                    )
                dependency_actors = {
                    value["executed_by"]
                    for dependency in dependencies
                    if (value := connection.execute(
                        "SELECT executed_by FROM workflow_steps WHERE case_id=? AND step_no=?",
                        (case_id, dependency),
                    ).fetchone()) is not None and value["executed_by"]
                }
                if actor in dependency_actors:
                    raise WorkflowError("verification actor must be independent from the executor")
                updates = {"status": "VERIFIED", "verified_by": actor}

            assignments = ", ".join(f"{name}=?" for name in updates)
            connection.execute(
                f"UPDATE workflow_steps SET {assignments}, updated_at=? WHERE case_id=? AND step_no=?",
                (*updates.values(), now, case_id, step_no),
            )
            payload = json.dumps(
                {"case_id": case_id, "step_no": step_no, "action": action, "actor": actor, "role": role, "occurred_at": now},
                sort_keys=True,
                separators=(",", ":"),
            )
            signature = self._signature(payload)
            connection.execute(
                "INSERT INTO workflow_events (case_id,step_no,action,actor,role,occurred_at,signature) VALUES (?,?,?,?,?,?,?)",
                (case_id, step_no, action, actor, role, now, signature),
            )
        return {"case_id": case_id, "step_no": step_no, "action": action, "status": updates["status"], "signature": signature}

    def summary(self) -> dict[str, int]:
        with self._connect() as connection:
            rows = connection.execute("SELECT status, COUNT(*) count FROM workflow_steps GROUP BY status").fetchall()
        return {row["status"]: row["count"] for row in rows}

    def case(self, case_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM workflow_steps WHERE case_id=? ORDER BY step_no", (case_id,)
            ).fetchall()
        return [dict(row) | {"dependencies": json.loads(row["dependencies_json"])} for row in rows]
