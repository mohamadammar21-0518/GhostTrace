from __future__ import annotations

import hashlib
import hmac
import time
import uuid

from sqlalchemy import JSON, Column, Float, Integer, MetaData, String, Table, create_engine, event, select
from sqlalchemy.pool import StaticPool

from .models import canonical


metadata = MetaData()
contracts = Table(
    "contracts", metadata,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(120), nullable=False, index=True),
    Column("creator", String(120), nullable=False),
    Column("approver", String(120)),
    Column("executor", String(120)),
    Column("status", String(40), nullable=False),
    Column("version", Integer, nullable=False, default=1),
    Column("plan", JSON, nullable=False),
    Column("plan_digest", String(64), nullable=False),
    Column("last_check", JSON),
    Column("created_at", Float, nullable=False),
    Column("next_check", Float),
    Column("head", String(64), nullable=False, default=""),
)
events = Table(
    "contract_events", metadata,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(120), nullable=False, index=True),
    Column("contract_id", String(36), nullable=False, index=True),
    Column("sequence", Integer, nullable=False),
    Column("payload", JSON, nullable=False),
    Column("previous", String(64), nullable=False),
    Column("signature", String(64), nullable=False),
)
jobs = Table(
    "contract_jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("tenant", String(120), nullable=False, index=True),
    Column("contract_id", String(36), nullable=False),
    Column("kind", String(24), nullable=False),
    Column("actor", String(120), nullable=False),
    Column("status", String(24), nullable=False),
    Column("attempts", Integer, nullable=False, default=0),
    Column("available_at", Float, nullable=False),
    Column("lease_until", Float),
    Column("lease_token", String(36)),
    Column("error_code", String(80)),
    Column("dedupe", String(64), nullable=False, unique=True),
)


def database(url: str):
    kwargs = {"pool_pre_ping": True}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
        if url.endswith(":memory:"):
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, **kwargs)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def pragmas(connection, _):
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA foreign_keys=ON")
    return engine


def initialize(engine):
    # Deliberate command, never implicit DDL in a production API request.
    metadata.create_all(engine)


def sign_event(key: bytes, previous: str, payload: dict) -> str:
    return hmac.new(key, (previous + canonical(payload)).encode(), hashlib.sha256).hexdigest()


def append_event(connection, contract, key: bytes, kind: str, actor: str, details=None):
    sequence = contract["version"] + 1
    payload = {
        "contract_id": contract["id"], "tenant": contract["tenant"], "sequence": sequence,
        "kind": kind, "actor": actor, "at": time.time(), "details": details or {},
    }
    signature = sign_event(key, contract["head"], payload)
    # Every mutation, including job completion, uses the same optimistic fence.
    changed = connection.execute(contracts.update().where(
        contracts.c.id == contract["id"], contracts.c.version == contract["version"]
    ).values(head=signature, version=sequence))
    if changed.rowcount != 1:
        raise Conflict("Concurrent contract update; retry with fresh state")
    connection.execute(events.insert().values(
        id=str(uuid.uuid4()), tenant=contract["tenant"], contract_id=contract["id"],
        sequence=sequence, payload=payload, previous=contract["head"], signature=signature,
    ))


class Conflict(ValueError):
    pass


def scoped(connection, tenant, contract_id):
    row = connection.execute(select(contracts).where(
        contracts.c.id == contract_id, contracts.c.tenant == tenant
    )).mappings().first()
    if row is None:
        raise KeyError("Contract not found")
    return dict(row)
