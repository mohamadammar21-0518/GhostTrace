# Evaluation Report

## Public sample baseline

```text
Sample cases: 32
Status accuracy: 32/32 (100.0%)
Exact-row accuracy: 28/32 (87.5%)
Step precision/recall/F1: 99.5%/97.9%/98.7%
Aligned field accuracy: 1118/1140 (98.1%)
Sequence accuracy: 28/32 (87.5%)
Validation problems: 0
```

## Participant-created evaluation cases

The following required focused cases are implemented in `code/tests/test_baseline.py` and pass:

1. **Historical-email-only identity:** an email found only in `user_audit_log.csv` resolves to the correct stable user.
2. **Evidence after `audit_at`:** a later absence observation can establish ownership but cannot replace the state visible at the audit cutoff.
3. **Retained tombstone with prohibited PII:** a tombstone containing direct identifiers is reported and redacted, never deleted.

Seven additional regression tests cover intent classification, all-request identity resolution, latest-state selection, safe remediation ordering, SQL wrapper classification, scoped JSON absence evidence, and identifiable support messages.

GhostTrace regression tests additionally verify deterministic proof hashes, privacy-safe identity fingerprints, three bounded temporal snapshots, explicit exclusion of evidence after `audit_at`, sorted JSONL output, and one trace per request.

## Failures found and improvements made

- Early versions trusted timestamps embedded in rows even when the evidence was captured later. Effective observation time is now the later of row time and capture time.
- Identifier-free workflow resources were initially missed. Account and analytics events are now joined through bounded workflow windows, result claims, ownership exclusions, and corroborating evidence.
- Interleaved traces in plain, JSON, and cloud-style logs were parsed inconsistently. Trace extraction now supports all three formats.
- Compliant analytics inference previously added false-positive steps to already incomplete cases. It now runs only when the observed plan has no policy violation.
- Empty JSON snapshots were not usable as negative evidence. Scoped JSON collections now support evidence-backed absence checks.
- Screenshot OCR initially joined every identity to every resource on a dashboard. OCR/PDF facts now use local text windows for multi-resource documents.

## Known limitations

Four public sample rows remain non-exact. Three require retained/account resource identifiers that do not occur in participant-visible evidence, and one contains multiple same-result account events inside the same workflow window without a grounded subject link. The implementation deliberately avoids case-specific mappings or organizer-only data.

The unresolved joins are surfaced in GhostTrace rather than guessed. This preserves the evidence boundary while making the limitation inspectable during judging.

## Intent-classification benchmark

A separate 40-case synthetic benchmark covers seven languages, direct and indirect deletion, negation, field-level removal, access, correction, export, marketing opt-out, and retention carveouts.

| Mode | Accuracy | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| Deterministic only | 77.5% | 67.9% | 100.0% | 80.9% |
| Gemini only | 100.0% | 100.0% | 100.0% | 100.0% |
| Validated hybrid | 100.0% | 100.0% | 100.0% | 100.0% |

The measured Gemini run used `gemini-3.5-flash-lite`, one successful provider attempt, 1,163 input tokens, 1,172 output tokens, and no retry or failure. See `intent_benchmark_report.md` and `intent_benchmark_results.json` for methodology and language slices. The benchmark is reported separately from the final 518-row audit, which remains deterministic and offline.
