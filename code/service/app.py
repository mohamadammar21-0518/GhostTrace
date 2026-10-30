from __future__ import annotations

import os

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from .connectors import configured_connectors
from .contracts import Contracts
from .coverage import inspect_coverage
from .database import Conflict, contracts, database, jobs
from .models import ApprovalInput, ContractInput, RestoreEvent
from .security import authenticate, bearer, credentials_from_environment, require


def configured_service():
    url = os.environ["GHOSTTRACE_DATABASE_URL"]
    if os.environ.get("GHOSTTRACE_ENV", "development") == "production" and not url.startswith("postgresql"):
        raise ValueError("Production mode requires PostgreSQL")
    return Contracts(database(url), os.environ["GHOSTTRACE_SIGNING_KEY"].encode(), configured_connectors(),
                     execution_enabled=os.environ.get("GHOSTTRACE_EXECUTION_ENABLED", "false").lower() == "true")


def create_app(service=None, principals=None):
    service = service or configured_service()
    principals = principals if principals is not None else credentials_from_environment()
    if not principals:
        raise ValueError("No authenticated principals configured")
    app = FastAPI(title="GhostTrace Deletion Contracts", version="0.2.0", docs_url="/docs")
    app.state.contracts = service

    def identity(credentials=Depends(bearer)):
        return authenticate(principals, credentials)

    @app.exception_handler(Conflict)
    async def conflict(_, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(IntegrityError)
    async def racing_write(_, exc):
        return JSONResponse(status_code=409, content={"detail": "Concurrent write; retry the request"})

    @app.exception_handler(KeyError)
    async def missing(_, exc):
        return JSONResponse(status_code=404, content={"detail": "Resource not found"})

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def readiness(principal=Depends(identity)):
        with service.engine.connect() as connection:
            connection.execute(select(contracts.c.id).limit(1))
        return {"status": "ready", "execution_enabled": service.execution_enabled}

    @app.post("/v1/contracts", status_code=201)
    def create(payload: ContractInput, principal=Depends(identity)):
        require(principal, "requester")
        return service.create(principal, payload)

    @app.get("/v1/contracts/{identifier}")
    def get(identifier: str, principal=Depends(identity)):
        return service.get(principal.tenant, identifier)

    @app.post("/v1/contracts/{identifier}/approve")
    def approve(identifier: str, payload: ApprovalInput, principal=Depends(identity)):
        require(principal, "reviewer")
        return service.approve(principal, identifier, payload.plan_digest)

    @app.post("/v1/contracts/{identifier}/execute", status_code=202)
    def execute(identifier: str, idempotency_key: str = Header(min_length=1, max_length=120), principal=Depends(identity)):
        require(principal, "operator")
        return service.enqueue(principal, identifier, "EXECUTE", idempotency_key)

    @app.post("/v1/contracts/{identifier}/verify", status_code=202)
    def verify(identifier: str, idempotency_key: str = Header(min_length=1, max_length=120), principal=Depends(identity)):
        require(principal, "verifier")
        return service.enqueue(principal, identifier, "VERIFY", idempotency_key)

    @app.get("/v1/contracts/{identifier}/integrity")
    def integrity(identifier: str, principal=Depends(identity)):
        return service.verify_log(principal.tenant, identifier)

    @app.get("/v1/contracts/{identifier}/coverage")
    def coverage(identifier: str, principal=Depends(identity)):
        return inspect_coverage(service, principal.tenant, identifier)

    @app.get("/v1/jobs/{identifier}")
    def job(identifier: str, principal=Depends(identity)):
        with service.engine.connect() as connection:
            result = connection.execute(select(jobs).where(jobs.c.id == identifier, jobs.c.tenant == principal.tenant)).mappings().first()
            if not result:
                raise HTTPException(404, "Job not found")
            return {k: v for k, v in result.items() if k != "lease_token"}

    @app.post("/v1/events/restore", status_code=202)
    def restore(payload: RestoreEvent, principal=Depends(identity)):
        require(principal, "operator", "verifier")
        return {"jobs": service.restore_event(principal, payload.connector, payload.event_id)}

    return app
