# Systematic Calibration Report

## Data boundary

Calibration uses only the 32 participant-visible public sample requests and their public sample answers. The 518-row evaluation file has no labels and is never used as training or calibration truth. Organizer-only data is never loaded.

| Input | SHA-256 |
|---|---|
| sample_deletion_requests.csv | `fe08461a78fc04f1aadb076c54010ebe2b35bd599a09df2fd014683cc8914c22` |
| sample_output.csv | `11bb0f1ab2956e2a8b1b082225b8ef76e07ec112e61e5108cf5819f269eac239` |

## Acceptance gates

| Gate | Result |
|---|---|
| status accuracy 100 percent | PASS |
| step f1 at least 98 7 percent | PASS |
| output validation clean | PASS |
| no evaluation training data | PASS |

Overall calibration result: **PASS**

## Metrics

- Status accuracy: 32/32 (100.0%)
- Exact rows: 28/32 (87.5%)
- Step precision/recall/F1: 99.5%/97.9%/98.7%
- Sequence accuracy: 28/32 (87.5%)
- Validation problems: 0

## Intent routing coverage

- Explicit deletion: 32
- Explicit non-deletion: 0
- Ambiguous and eligible for LLM assistance: 0

## Exact-row error analysis

| Case | Status match | Sequence match | Expected steps | Predicted steps | Missing | Extra |
|---|---|---|---:|---:|---:|---:|
| case_04 | yes | no | 2 | 1 | 1 | 0 |
| case_18 | yes | no | 14 | 13 | 1 | 0 |
| case_20 | yes | no | 8 | 7 | 1 | 0 |
| case_23 | yes | no | 8 | 8 | 1 | 1 |

## Calibration protocol

1. Add a generic regression case before changing a rule or prompt.
2. Make the smallest evidence-grounded change; never add case-ID mappings.
3. Run unit tests, this calibration, and strict output validation.
4. Accept a change only when all gates pass and no existing regression worsens.
5. Keep the 518 evaluation requests and organizer-only truth outside calibration.
6. Record final LLM usage only from the run that produced the submitted output.
