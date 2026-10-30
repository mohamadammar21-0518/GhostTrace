from __future__ import annotations

import csv
import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from audit.engine import DeletionAuditEngine
from audit.tracing import build_ghosttrace
from config import REPO_ROOT, get_settings
from operators import build_case_operator_plan


class AuditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=120)
    email: str = Field(min_length=3, max_length=320)
    requested_at: AwareDatetime
    reported_status: str
    reported_at: AwareDatetime
    audit_at: AwareDatetime
    request_text: str = Field(min_length=1, max_length=10_000)

    @model_validator(mode="after")
    def validate_timeline(self) -> "AuditRequest":
        if self.audit_at < self.requested_at:
            raise ValueError("audit_at must not precede requested_at")
        if self.audit_at < self.reported_at:
            raise ValueError("audit_at must not precede reported_at")
        return self

    def engine_row(self) -> dict[str, str]:
        def iso(value: datetime) -> str:
            return value.isoformat().replace("+00:00", "Z")

        return {
            "case_id": self.case_id,
            "email": self.email,
            "requested_at": iso(self.requested_at),
            "reported_status": self.reported_status,
            "reported_at": iso(self.reported_at),
            "audit_at": iso(self.audit_at),
            "request_text": self.request_text,
        }


class ArtifactStore:
    """Read-only projection of generated artifacts for the product API."""

    def __init__(self, root: Path = REPO_ROOT):
        self.root = root
        self.mode = "full_artifacts"
        self.results = self._load_results(root / "output.csv")
        self.traces = self._load_jsonl(root / "ghosttrace.jsonl")
        self.operator_plan = self._load_json(root / "operator_plan.json", {"summary": {}, "cases": []})
        self.operators = {
            item["case_id"]: item for item in self.operator_plan.get("cases", [])
        }
        if not self.results:
            self._load_sanitized_demo(root / "portfolio-site" / "dist" / "data" / "demo.json")

    def _load_sanitized_demo(self, path: Path) -> None:
        payload = self._load_json(path, {})
        cases = payload.get("cases", []) if isinstance(payload, dict) else []
        if not cases:
            return
        self.mode = "sanitized_demo"
        self.results = {
            item["case_id"]: {
                "case_id": item["case_id"],
                "deletion_status": item["decision"],
                "steps": item.get("steps", []),
            }
            for item in cases
        }
        self.traces = {item["case_id"]: item for item in cases}
        self.operators = {
            item["case_id"]: {
                "case_id": item["case_id"],
                "risk_score": item.get("risk_score", 0),
                "needs_human_approval": item.get("needs_human_approval", False),
                "assignments": item.get("operators", []),
            }
            for item in cases
        }
        self.operator_plan = {
            "summary": payload.get("summary", {}).get("operator_plan", {}),
            "cases": list(self.operators.values()),
        }

    @staticmethod
    def _load_results(path: Path) -> dict[str, dict[str, Any]]:
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return {
                row["case_id"]: {
                    "case_id": row["case_id"],
                    "deletion_status": row["deletion_status"],
                    "steps": json.loads(row["steps_json"]),
                }
                for row in csv.DictReader(handle)
            }

    @staticmethod
    def _load_jsonl(path: Path) -> dict[str, dict[str, Any]]:
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as handle:
            values = [json.loads(line) for line in handle if line.strip()]
        return {item["case_id"]: item for item in values}

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default

    def summary(self) -> dict[str, Any]:
        statuses: dict[str, int] = {}
        for result in self.results.values():
            status = result["deletion_status"]
            statuses[status] = statuses.get(status, 0) + 1
        return {
            "case_count": len(self.results),
            "trace_count": len(self.traces),
            "statuses": dict(sorted(statuses.items())),
            "operator_plan": self.operator_plan.get("summary", {}),
            "read_only": True,
            "artifact_mode": self.mode,
        }

    def list_cases(
        self, *, status: str | None = None, query: str = "", offset: int = 0, limit: int = 50
    ) -> dict[str, Any]:
        needle = query.strip().casefold()
        items = []
        for case_id in sorted(self.results):
            result = self.results[case_id]
            if status and result["deletion_status"] != status:
                continue
            if needle and needle not in case_id.casefold():
                continue
            operator = self.operators.get(case_id, {})
            items.append({
                "case_id": case_id,
                "deletion_status": result["deletion_status"],
                "step_count": len(result["steps"]),
                "risk_score": operator.get("risk_score", 0),
                "needs_human_approval": operator.get("needs_human_approval", False),
            })
        return {"total": len(items), "offset": offset, "limit": limit, "items": items[offset:offset + limit]}

    def case(self, case_id: str) -> dict[str, Any] | None:
        result = self.results.get(case_id)
        if result is None:
            return None
        return {
            "result": result,
            "ghosttrace": self.traces.get(case_id),
            "operator_plan": self.operators.get(case_id),
        }


class EngineProvider:
    """Lazy initialization keeps health and artifact reads fast."""

    def __init__(self):
        self._engine: DeletionAuditEngine | None = None
        self._lock = threading.Lock()

    def get(self) -> DeletionAuditEngine:
        dataset_dir = get_settings().dataset_dir
        if not (dataset_dir / "user_identities.csv").is_file():
            raise FileNotFoundError("The full synthetic dataset is not included in the public portfolio release")
        if self._engine is None:
            with self._lock:
                if self._engine is None:
                    self._engine = DeletionAuditEngine(get_settings().dataset_dir)
        return self._engine


store = ArtifactStore()
engines = EngineProvider()
app = FastAPI(
    title="GhostTrace API",
    version="1.0.0",
    description="Evidence-backed personal-data deletion assurance. Read-only by design.",
)


@app.get("/health")
def health() -> dict[str, Any]:
    dataset_available = (get_settings().dataset_dir / "user_identities.csv").is_file()
    return {
        "status": "ok", "engine_initialized": engines._engine is not None, "read_only": True,
        "artifact_mode": store.mode, "live_audit_available": dataset_available,
    }


@app.get("/api/summary")
def summary() -> dict[str, Any]:
    return store.summary()


@app.get("/api/cases")
def cases(
    status: str | None = Query(default=None),
    query: str = Query(default="", max_length=120),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    if status is not None and status not in {"COMPLETE", "INCOMPLETE", "NOT_APPLICABLE"}:
        raise HTTPException(status_code=422, detail="invalid deletion status")
    return store.list_cases(status=status, query=query, offset=offset, limit=limit)


@app.get("/api/cases/{case_id}")
def case(case_id: str) -> dict[str, Any]:
    value = store.case(case_id)
    if value is None:
        raise HTTPException(status_code=404, detail="case not found")
    return value


@app.post("/api/audits")
def audit(payload: AuditRequest) -> dict[str, Any]:
    from audit.intent import explicit_deletion_intent
    if explicit_deletion_intent(payload.request_text) is None:
        raise HTTPException(status_code=422, detail="Ambiguous deletion intent requires human review")
    request = payload.engine_row()
    try:
        engine = engines.get()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    try:
        result = engine.audit(request)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    steps = json.loads(result["steps_json"])
    public_result = {
        "case_id": result["case_id"],
        "deletion_status": result["deletion_status"],
        "steps": steps,
    }
    return {
        "result": public_result,
        "ghosttrace": build_ghosttrace(engine, request, result),
        "operator_plan": build_case_operator_plan(result["case_id"], result["deletion_status"], steps),
        "execution_notice": "No destructive action was executed; this is a read-only audit and proposed plan.",
    }


site_dir = REPO_ROOT / "portfolio-site" / "dist"
if site_dir.is_dir():
    from fastapi.staticfiles import StaticFiles

    app.mount("/", StaticFiles(directory=site_dir, html=True), name="portfolio")
