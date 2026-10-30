# Intent Classification Benchmark

> HISTORICAL DEVELOPMENT RESULT — superseded methodology. The scores below reused one batch response to simulate hybrid routing and tuned rules on these same 40 cases. They are not an independently executed production-hybrid or held-out evaluation. The current runner calls the actual hybrid augmenter separately. That corrected provider-backed run is pending; no new model score is claimed.

This benchmark uses 40 synthetic, labeled requests spanning direct and indirect deletion, negation, field-level removal, access, correction, export, marketing opt-out, retention carveouts, and seven languages. No participant labels or private user data are used.

## Comparison

| Mode | Accuracy | Precision | Recall | F1 | Errors |
|---|---:|---:|---:|---:|---:|
| Deterministic only | 77.5% | 67.9% | 100.0% | 80.9% | 9 |
| Gemini only | 100.0% | 100.0% | 100.0% | 100.0% | 0 |
| Validated hybrid | 100.0% | 100.0% | 100.0% | 100.0% | 0 |

The hybrid route uses deterministic rules for explicit cases, calls the model only for ambiguous cases, validates the complete response schema, and falls back to the deterministic prediction on failure.

## Language slices

| Language | Deterministic | Hybrid |
|---|---:|---:|
| de | 2/4 | 4/4 |
| en | 17/20 | 20/20 |
| es | 3/4 | 4/4 |
| fr | 3/4 | 4/4 |
| ja | 2/2 | 2/2 |
| ko | 2/2 | 2/2 |
| pt | 2/4 | 4/4 |

## Provider telemetry

- Status: completed
- Provider/model: gemini/gemini-3.5-flash-lite
- Logical calls: 1
- Provider attempts: 1
- Failed attempts: 0
- Input/output tokens: 1163/1172
- Wall time: 2986 ms
- Estimated cost: $0.00 (configured free-tier assumption)

## Reproduce

```powershell
$env:LLM_ENABLED="true"
$env:LLM_PROVIDER="gemini"
python code\evaluation\intent_benchmark.py
```

The benchmark exits non-zero if the provider is unavailable unless `--allow-unavailable` is supplied. Credentials are loaded from the environment or an uncommitted `.env` file and are never written to results.
