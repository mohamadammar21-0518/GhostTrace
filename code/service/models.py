from __future__ import annotations

import hashlib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    connector: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")
    resource: str = Field(min_length=1, max_length=512)
    treatment: Literal["DELETE", "RETAIN", "REDACT"]
    fields: list[str] = Field(default_factory=list, max_length=20)
    depends_on: list[int] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_fields(self):
        if (self.treatment == "REDACT") != bool(self.fields):
            raise ValueError("Only REDACT requires a nonempty field list")
        if any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,62}", name) for name in self.fields):
            raise ValueError("Invalid redaction field")
        return self


class ContractInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    subject_ref: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,120}$")
    request_text: str = Field(min_length=1, max_length=10000)
    policy_version: str = Field(min_length=1, max_length=80)
    authorization_ref: str = Field(min_length=1, max_length=200)
    targets: list[Target] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_graph(self):
        seen = set()
        for index, target in enumerate(self.targets):
            identity = (target.connector, target.resource)
            if identity in seen:
                raise ValueError("A resource must have exactly one treatment")
            seen.add(identity)
            if any(dep < 0 or dep >= index for dep in target.depends_on):
                raise ValueError("Dependencies must refer to earlier target indexes")
        return self


class ApprovalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    plan_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    # This is an authenticated human attestation, not a model inference.
    authorization_confirmed: Literal[True]


class RestoreEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,120}$")
    connector: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")


def intent_triage(text: str) -> str:
    """Untrusted language is triage only; approval is always required for execution."""
    from audit.intent import explicit_deletion_intent
    value = explicit_deletion_intent(text)
    return "REVIEW_REQUIRED" if value is None else "DELETION" if value else "NON_DELETION"
