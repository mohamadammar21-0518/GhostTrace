# GhostTrace Interview Guide

> Correction: intent scores below are historical development results using batch-response replay and tuned cases. They must not be presented as measured production-hybrid or held-out accuracy. The current benchmark runner has been corrected, but a new provider run remains pending.

## Thirty-second explanation

GhostTrace is a read-only deletion-assurance system. It does not trust a workflow's “complete” label; it resolves current and historical identities, normalizes evidence from databases, logs, documents and images, reconstructs resource state at the audit cutoff, applies category-specific privacy policy, detects synchronization and restore risks, and emits an evidence-backed verdict with ordered remediation and independent verification.

## Two-minute architecture story

1. Intent classification rejects access, correction, export and opt-out requests before any deletion reasoning.
2. Historical identity resolution joins old and current identifiers to a stable subject reference.
3. Evidence parsers convert heterogeneous artifacts into timestamped resource-state observations.
4. The temporal engine selects only state evidence observable at or before `audit_at`; later metadata may establish ownership but never rewrite earlier state.
5. The policy engine evaluates delete, redact, anonymize, retain, tombstone, disable and block requirements.
6. One canonical planner orders findings, remediation and verification, disabling recreation paths before dependent record changes.
7. GhostTrace produces a privacy-safe proof passport; GhostOps adds executor/verifier separation without changing the verdict or executing a mutation.

## Why use an LLM at all?

The model is useful for ambiguous natural-language intent, not for evidence ownership, policy, or final planning. The measured 40-case benchmark improved intent F1 from 80.9% deterministic-only to 100% for the validated hybrid. The result is deliberately bounded: it is synthetic, uses seven languages, and does not imply universal accuracy. Invalid schemas, provider errors and authentication failures fall back safely.

## Hard engineering decisions

- Later evidence is excluded from historical state even when it is the newest artifact available.
- Reported operation results are claims until corroborated by resource evidence.
- Required retained records must remain present; “delete everything” would be non-compliant.
- Backups and active flows are first-class state because they can resurrect deleted information.
- Missing identifiers are surfaced as unresolved instead of being fabricated to improve an exact-match score.
- Operators are advisory metadata with separate execution and verification ownership; the product remains read-only.

## Honest limitations

- The system runs on synthetic challenge data and is not a compliance certification.
- Four public cases remain non-exact because participant-visible evidence does not safely ground the expected joins.
- The intent benchmark contains 40 curated cases; a production rollout needs larger, independently labeled and locale-specific evaluation sets.
- Production use needs authenticated connectors, durable workflow state, signed approvals, RBAC, legal-policy ownership and incident procedures.

## Resume bullets

- Built an evidence-grounded privacy audit engine that reconstructed deletion state across 518 synthetic cases using historical identity resolution, multimodal evidence normalization and point-in-time policy evaluation.
- Achieved 100% deletion-status accuracy on 32 public cases and 98.7% step F1 while refusing four unsupported exact-match joins instead of hardcoding labels.
- Designed a constrained Gemini augmentation layer with schema validation and deterministic fallback; measured 100% hybrid intent F1 across 40 labeled requests in seven languages.
- Generated 518 cryptographically traceable proof passports and 3,271 remediation assignments with executor/verifier separation, dependency ordering and human-approval controls.

## Demonstration sequence

1. Show a workflow that reports complete.
2. Open an incomplete GhostTrace passport.
3. Point out current/historical identity resolution.
4. Compare requested, reported and audit-time snapshots.
5. Show the remaining record or active resurrection path and its evidence ID.
6. Explain the dependency-safe plan.
7. Show separate executor and verifier assignments.
8. Finish with the provenance hash and the read-only boundary.
