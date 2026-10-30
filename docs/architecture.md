# GhostTrace Architecture

## Purpose

GhostTrace is a read-only deletion-assurance system. It determines whether an authorized deletion request reached the policy-required state across primary stores, replicas, logs, exports, support artifacts, analytics data, archives, backups, and processes capable of recreating data.

It does not execute destructive changes. It produces evidence-backed findings and a proposed, approval-aware operational plan.

## System boundary

```text
Participant-visible evidence
          │
          ▼
┌───────────────────────────┐
│ Identity resolution       │ current + historical identifiers
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ Evidence normalization    │ CSV / JSON / SQL / logs / text / PDF / image
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ Temporal state engine     │ latest grounded fact at or before audit_at
└─────────────┬─────────────┘
              ▼
┌───────────────────────────┐
│ Policy and risk engine    │ delete / redact / anonymize / retain / disable / block
└─────────────┬─────────────┘
              ├──────────────► output.csv-compatible result
              ├──────────────► GhostTrace proof passport
              └──────────────► GhostOps operator plan
```

## Core modules

| Module | Responsibility |
|---|---|
| `audit/identity.py`, `IdentityIndex` | Resolve request identities through current and historical values. |
| `audit/evidence.py`, `EvidenceIndex` | Parse and index participant-visible evidence. |
| `audit/engine.py` | Reconstruct state at the cutoff and apply policy. |
| `audit/planning.py` | Create canonical findings, remediation, and verification ordering. |
| `audit/tracing.py` | Create privacy-safe temporal proof passports. |
| `operators.py` | Add accountable execution ownership and dependencies. |
| `api.py` | Expose read-only artifact and on-demand audit endpoints. |
| `export_portfolio_demo.py` | Produce a sanitized static demonstration dataset. |

## LLM boundary

The optional model layer is proposal-only. It can assist ambiguous intent, grounded visual extraction, and selection among already discovered candidates. Every response is schema-validated. Models cannot:

- create unknown evidence or resources;
- override the `audit_at` cutoff;
- change policy actions;
- change canonical ordering;
- bypass output validation; or
- execute remediation.

Provider failures degrade to deterministic behavior and are recorded in usage telemetry.

## Performance approach

Evidence is parsed and normalized once. Searchable representations and resource relationships are indexed once. Subject-to-evidence ownership candidates are cached independently of temporal state, allowing requested, reported, and audit-time replays to reuse the expensive identity join while applying their own cutoff filters.

## Deployment modes

- **Offline CLI:** deterministic batch processing with no API key.
- **Optional augmented CLI:** free-tier Gemini or Groq assists bounded tasks.
- **Read-only API:** FastAPI serves generated artifacts and on-demand audits.
- **Static portfolio:** a sanitized, buildless investigation console deployable without backend access.
