# Case Study: When “Complete” Does Not Mean Deleted

> Evaluation correction: the intent results below are historical development results. The hybrid calculation reused a batch response and used cases involved in tuning; it is not an independent production-hybrid or held-out measurement. New service work and outstanding release gates are described in `contracts-service.md`.

## Problem

A deletion workflow may remove the primary account and still leave personal information in a replica, support attachment, export, search index, analytics profile, log, or backup. Synchronization and restore systems may recreate data after a successful deletion operation. A green workflow status is therefore not proof of compliance.

## Approach

GhostTrace models deletion assurance as temporal evidence reconstruction:

1. Decide whether the request actually authorizes deletion.
2. Resolve the person through current and historical identifiers.
3. Normalize heterogeneous evidence into resource-state observations.
4. Reconstruct the latest grounded state at the requested cutoff.
5. Apply category-specific retention and deletion policy.
6. Identify remaining records and paths capable of recreation.
7. Generate canonical remediation and verification steps.
8. Produce a privacy-safe proof passport and accountable operator plan.

## Engineering decisions

- Deterministic policy and ordering are preferred over unconstrained model generation.
- Optional LLM output is treated as a proposal and validated against grounded candidates.
- Ownership discovery may use later metadata, but later state evidence never changes an earlier verdict.
- Evidence indexes and subject candidate caches reduce repeated global scans.
- The public demonstration contains only synthetic, sanitized data.
- Destructive changes remain outside the product boundary.

## Results

- 100% deletion-status accuracy on 32 public cases.
- 98.7% step F1 and 98.1% aligned-field accuracy.
- 63 automated tests across the deterministic engine, LLM fallback, intent benchmarking, API, demo-data sanitation, and release packaging.
- 518-row validated full output.
- 518 deterministic GhostTrace passports.
- 3,271 accountable GhostOps assignments with no executor/verifier conflicts.
- 40-case, seven-language intent benchmark: deterministic F1 80.9%, Gemini-only F1 100%, validated-hybrid F1 100%.
- One real provider call with 1,163 input tokens, 1,172 output tokens, no retries, and no failed attempts.

The first provider-backed benchmark found one hybrid false positive: a request to delete an incorrect phone number while retaining everything else. That wording was incorrectly accepted by the explicit rule boundary before the model could review it. The boundary was corrected, covered by a regression test, and the benchmark was rerun to 100% hybrid accuracy. This is a bounded synthetic benchmark, not a claim of universal language understanding.

## Limitation handled deliberately

Four public cases are not exact. Three expected identifiers are absent from participant-visible evidence, and one account join remains ambiguous between same-result workflow events. The system refuses case-specific mappings or invented links. This protects evidence integrity and hidden-set generalization at the expense of superficial public exact-match gains.

## Portfolio relevance

The project demonstrates applied AI, privacy engineering, temporal reasoning, multimodal evidence processing, deterministic planning, API design, security boundaries, testing, observability, and explainable operations in one cohesive system.
