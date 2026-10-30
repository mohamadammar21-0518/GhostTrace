# GhostTrace deletion contracts service

## Scope and release status

This is a production-oriented release candidate, not a certified production deployment. The original challenge auditor remains read-only. The separate `service.app` API can change records only when execution is enabled, a human reviewer approves the immutable target plan, and a different operator submits execution. A separate verifier checks the result. Never point initial testing at customer data.

The distinctive feature is a **reopenable deletion contract**: completion is a monitored assertion, not a permanent badge. Scheduled checks and authenticated restore events can reopen a contract when deleted data reappears. Reopened work requires fresh approval before further deletion. An HMAC-linked event history records the evidence and decisions without storing raw record contents.

Supported execution is deliberately narrow: DELETE, RETAIN, and allowlisted field REDACT in a configured PostgreSQL table; DELETE and RETAIN in a configured, never-versioned S3 bucket. This is not automatic discovery of every copy or a replacement for the challenge's 15-rule reasoning engine. Operators supply the bounded target plan and its policy and authorization references for human review. Do not infer legal compliance from a COMPLETE status.

## Local setup (PowerShell)

Use a dedicated virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r code/requirements-service.txt
$env:PYTHONPATH = "$PWD\code"
```

Set these environment variables using your secret manager or private shell session; do not paste real values into logs or commit them:

| Variable | Value |
|---|---|
| `GHOSTTRACE_DATABASE_URL` | SQLAlchemy URL `postgresql+psycopg://...` for a dedicated service database |
| `GHOSTTRACE_SIGNING_KEY` | Random secret of at least 32 bytes, retained securely across restarts |
| `GHOSTTRACE_PRINCIPALS` | JSON array of token digests and identities, described below |
| `GHOSTTRACE_CONNECTORS` | JSON object of server-controlled connectors |
| `GHOSTTRACE_EXECUTION_ENABLED` | `false` initially; explicitly enable only for approved test data |
| `GHOSTTRACE_ENV` | `production` requires PostgreSQL; local unit tests use SQLite |

Principals have `token_sha256`, `tenant`, `actor`, and `role` fields. Hash a securely generated bearer token with SHA-256; store only its digest in the principals configuration. Assign distinct actors and separate tokens to requester, reviewer, operator, and verifier. Viewer tokens can read their tenant's contracts. Treat actor identifiers as security identities, not cosmetic labels. The caller sends its original token in `Authorization: Bearer ...`; never place tokens in URLs.

Connector configuration example (no credentials embedded):

```json
{"source":{"type":"postgres","dsn_env":"GHOSTTRACE_SOURCE_DSN","table":"records","redaction_fields":["email"]}}
```

Set the referenced source DSN separately. The source table must have `tenant_id`, `subject_ref`, and `resource_id` columns with a composite unique constraint. Use a dedicated least-privilege database role. S3 keys use `ghosttrace/{SHA256(canonical JSON tenant)}/{SHA256(canonical JSON subject)}/{resource}`; existing applications need an explicit mapping or adapter. Versioned and suspended-versioning buckets are rejected, and access errors are never interpreted as absence.

Initialize the new database, then start API and worker in separate terminals with identical configuration:

```powershell
python -m service.manage init-db
python -m uvicorn service.app:create_app --factory --host 127.0.0.1 --port 8001
# In the second configured terminal:
python -m service.worker
```

Open `http://127.0.0.1:8001/docs`. The existing `api:app` portfolio/demo server is separate and is not the authenticated service.

Docker alternative: populate an ignored `.env.service` with the variables above plus `GHOSTTRACE_DB_PASSWORD`. The database URL hostname is `contracts-db`, database/user `ghosttrace`; its password must match. Run `docker compose --env-file .env.service -f docker-compose.service.yml up --build`. This creates a persistent named database volume; do not use `down -v` unless intentionally discarding it. Execution defaults off. Container configuration is supplied, but a complete deployment acceptance test is still required.

## Contract lifecycle

### Audit review packets and current coverage

Generate an evidence-linked proposal from an existing passport (PowerShell, repository root):

```powershell
$env:PYTHONPATH="code"
python -m service.proposal --traces ghosttrace.jsonl --case case_100 --output work/case_100-proposal.json
```

The packet preserves source step numbers, evidence references, unsupported operations and unresolved mapping requirements. Its source digest identifies the input bytes logically through canonical JSON; it is not a signature or independent authenticity check. These packets require review and mapping before using the existing contract creation endpoint. Dataset resource IDs are not assumed to be live connector IDs. Unsupported flow/restore/anonymization controls remain explicit blockers; they must not be dropped to create a partial execution plan.

Authenticated `GET /v1/contracts/{id}/coverage` performs fresh, read-only observations for each declared target. It reports timestamps, observed counts, violations and unavailable connectors. Connector failures return UNVERIFIED and overall INCOMPLETE, without exposing exception text. It does not change the persisted contract status; the worker verification lifecycle remains responsible for that. VERIFIED_IN_SCOPE means only the declared targets were observed as compliant. Discovery completeness remains false because the service cannot prove that every external data copy was enumerated.

1. Requester calls `POST /v1/contracts` with subject_ref, request_text, policy_version, authorization_ref and targets. Target dependencies refer to earlier zero-based target indexes. Unknown intent remains review-required; no LLM grants execution authority.
2. Reviewer inspects the returned plan and calls `/v1/contracts/{id}/approve` with its `plan_digest` and `authorization_confirmed: true`. The reviewer must independently establish ownership, authorization, legal holds and policy scope.
3. Operator calls `/v1/contracts/{id}/execute` with an `Idempotency-Key` header. Worker processes dependencies in order; failed dependencies block downstream mutation. Reuse the same key for a network retry.
4. Independent verifier calls `/v1/contracts/{id}/verify` with its own idempotency key. Execution alone cannot mark the contract COMPLETE.
5. `GET /v1/jobs/{id}`, `GET /v1/contracts/{id}` and `/integrity` show scoped outcomes. Worker periodically rechecks completed contracts. `POST /v1/events/restore` takes connector and event_id and schedules affected contracts for verification; it does not automatically delete restored records.

Jobs are persisted, claimed with leases, and retried up to three attempts. Mutations are idempotent, not transactionally atomic across connectors. A crash after a source change may cause the same operation to run again. Investigate FAILED contracts before reapproving. Keep the worker running for periodic checks to occur.

## Verification

```powershell
$env:LLM_ENABLED = 'false'
python -m unittest discover -s code/tests
python -m unittest discover -s code/integration -p test_contract_http.py
python -m pip install -r code/integration/requirements.txt
python code/integration/run_connectors.py
python code/main.py eval --assert-baseline
```

The connector script requires Docker and starts a fresh PostgreSQL container with synthetic records, random credentials, no host mounts and a loopback-only port. It removes only the container it created. S3 is emulated with Moto, **not tested against live AWS**. No paid LLM is required. The historical 40-case intent benchmark is a tuned regression set, not held-out model accuracy; the corrected runner must be rerun before publishing a new provider comparison.

## Required before real customer deployment

- Independent security review, threat model and approved retention/legal-hold policy; verify plans against authoritative source ownership.
- TLS gateway, managed identity/token rotation and revocation, rate limiting, request size limits, and isolated network permissions.
- Live target-specific connector acceptance tests, version-aware object retention where needed, and restore/recreation testing under concurrent writes.
- Load/concurrency tests, monitored job failures, alert delivery, on-call runbooks and recovery drills.
- Backups for service state, tested recovery and versioned schema migrations (current initialization only creates v1 tables).
- Managed signing-key storage/rotation and externally anchored audit checkpoints. The HMAC chain detects edits without the key; it cannot prove integrity against an administrator who possesses both the key and database, or detect rollback to a complete earlier snapshot without external anchoring.
- Explicit evidence/request retention policy and redaction. Request text and subject references are sensitive even though connector record contents are not logged.
- Pin and scan deployment dependencies/images, define resource limits and patch lifecycle. Do not expose the legacy demo API publicly as the production service.
