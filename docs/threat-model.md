# Threat Model and Safety Boundaries

## Protected properties

- Correct subject resolution without cross-person joins.
- Decisions based only on evidence available at or before `audit_at`.
- No organizer-only, hidden, or fabricated evidence.
- No API keys or raw personal information in logs, traces, archives, or the public demo.
- No destructive remediation without an external approval and execution system.
- Reproducible output and trace provenance.

## Principal risks and controls

| Risk | Control |
|---|---|
| LLM hallucination | Candidate-constrained prompts, schema validation, deterministic policy and planning, safe fallback. |
| Later evidence changes history | Effective observation timestamps and mandatory `audit_at` filtering. |
| Common names create false joins | Names are excluded from global evidence search tokens. |
| Historical identifier is missed | Current identity data is merged with the identity audit log. |
| Workflow claims are trusted | Activity status is treated as a claim until evidence establishes state. |
| Deleted data is recreated | Active data-flow and restore-risk findings precede dependent record changes. |
| Required retained data is over-deleted | Policy distinguishes retain, redact, anonymize, and tombstone states. |
| Operator self-verifies | Execution and verification operators must differ; validation rejects conflicts. |
| Public demo exposes PII | Export removes stable subject references, excludes raw evidence, and rejects email-shaped content in tests. |
| API becomes a destructive control plane | API is read-only and returns an explicit non-execution notice. |
| Secret enters package | `.env`, caches, datasets, and credentials are excluded and archive scans are part of release checks. |

## Non-goals

GhostTrace is not legal advice, a compliance certification, an identity-verification service, or an automated deletion executor. Production use would require organization-specific policy review, authenticated connectors, durable authorization, signed approvals, and controlled change-management integration.
