# Usage Report

## Final run

- Run mode: LLM: gemini/gemini-3.5-flash-lite
- Pricing-tier assumption: free

| Provider | Model | Logical results | Provider attempts | Retry attempts | Failed attempts | Input tokens | Output tokens | Estimated cost |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| gemini | gemini-3.5-flash-lite | 156 | 5 | 0 | 0 | 85590 | 10020 | $0.00* |

- Logical model results: 156
- Successful uncached provider responses: 5
- Provider attempts including retries: 5
- Failed provider attempts: 0
- Cache hits replayed: 151
- Total input tokens: 85590
- Total output tokens: 10020
- Total tokens: 95610
- Average tokens per request: 184.58
- Estimated total cost: $0.00*
- Estimated cost per request: $0.00*

## Deterministic fallback telemetry

| Stage and reason | Count |
|---|---:|
| None | 0 |

* `$0.00` is valid only for the configured free-tier assumption. The program never enables an LLM unless `LLM_ENABLED=true`; use a key attached only to a free-tier project when strict zero cost is required.
