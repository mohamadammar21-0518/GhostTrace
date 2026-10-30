from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import dataclass

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer


@dataclass(frozen=True)
class Principal:
    tenant: str
    actor: str
    role: str


bearer = HTTPBearer(auto_error=False)


def credentials_from_environment():
    """Only token digests are configured; plaintext tokens never enter persistent state."""
    entries = json.loads(os.environ.get("GHOSTTRACE_PRINCIPALS", "[]"))
    if not isinstance(entries, list) or not entries:
        raise ValueError("GHOSTTRACE_PRINCIPALS must contain configured principals")
    seen = set()
    for entry in entries:
        if set(entry) != {"token_sha256", "tenant", "actor", "role"}:
            raise ValueError("Invalid principal configuration")
        token_hash = entry["token_sha256"]
        if len(token_hash) != 64 or any(c not in "0123456789abcdef" for c in token_hash) or token_hash in seen:
            raise ValueError("Principal token digests must be unique SHA-256 values")
        seen.add(token_hash)
        if entry["role"] not in {"requester", "reviewer", "operator", "verifier", "viewer"}:
            raise ValueError("Unknown role")
        if not entry["actor"] or not entry["tenant"]:
            raise ValueError("Actor and tenant are required")
    return entries


def authenticate(entries, credentials: HTTPAuthorizationCredentials | None):
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(401, "Bearer authentication required", headers={"WWW-Authenticate": "Bearer"})
    token = hashlib.sha256(credentials.credentials.encode()).hexdigest()
    for entry in entries:
        if hmac.compare_digest(entry["token_sha256"], token):
            return Principal(entry["tenant"], entry["actor"], entry["role"])
    raise HTTPException(401, "Invalid credential")


def require(principal, *roles):
    if principal.role not in roles:
        raise HTTPException(403, "Role does not permit this action")
