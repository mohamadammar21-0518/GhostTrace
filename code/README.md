# Ghost Data Still Exists — deletion-audit agent

The submission is a deterministic deletion-audit engine with an optional, validated LLM augmentation layer. The default run is completely offline, makes zero model calls, requires no GPU, and costs $0.

## Setup

Python 3.10 or newer is required (3.12 is used in CI).

```text
python -m pip install -r code/requirements.txt
```

Screenshot OCR also needs the free Tesseract executable. On Windows:

```text
winget install --id UB-Mannheim.TesseractOCR --exact
```

The engine detects the standard Windows installation path. A 20 GB RAM laptop with no dedicated GPU is sufficient.

## Default zero-cost run

```text
python code/main.py
```

This reads `dataset/deletion_requests.csv`, writes the root `output.csv`, validates all 518 rows, and writes `code/evaluation/usage_report.md`. `LLM_ENABLED` defaults to `false`; merely setting an API key never enables network calls.

Useful commands:

```text
python code/main.py validate
python code/main.py eval --assert-baseline
python code/main.py calibrate
python code/main.py trace --input output.csv --output ghosttrace.jsonl
python code/main.py operators --input output.csv --output operator_plan.json
python code/main.py simulate
python code/main.py finalize
python -m unittest discover -s code/tests
python code/main.py package
```

`package` creates root `code.zip` with `main.py`, packages, tests, and both required evaluation reports at the archive root. It excludes the dataset, caches, secrets, virtual environments, Dockerfile, and nested archives.

## Optional free-tier LLM augmentation

The deterministic path is the submission-safe default. To test Gemini explicitly:

```text
set LLM_ENABLED=true
set LLM_PROVIDER=gemini
set GEMINI_API_KEY=your_key
python code/main.py
```

For PowerShell use `$env:LLM_ENABLED="true"` and corresponding `$env:` assignments. Groq is supported for text-only intent/state assistance with `LLM_PROVIDER=groq` and `GROQ_API_KEY`; image/PDF interpretation falls back to local OCR with Groq.

Before an augmented run, use `python code/main.py gemini-check`. It sends one synthetic prompt and prints a sanitized diagnostic without transmitting dataset content.

Defaults:

- Gemini: `gemini-3.5-flash-lite` through `google-genai`
- Groq: `qwen/qwen3.8-27b`
- Temperature: locked to `0`
- Cache: `.llm_cache/`
- Pricing assumption: `LLM_PRICING_TIER=free`

Provider free tiers and model availability can change. Use a key attached only to a free-tier project when strict zero cost is required. Never commit `.env` or credentials. An enabled run must pass `python code/main.py eval --assert-baseline` before its output is considered for submission.

## Architecture

1. Resolve the request email against current and historical identities.
2. Classify deletion intent; clear non-deletion language always overrides the LLM.
3. Parse JSON, SQL, logs, text, PDF, and PNG evidence into timestamped observations.
4. Ignore evidence captured after `audit_at`.
5. Optionally use grounded vision extraction and candidate-only state disambiguation.
6. Apply policy and generate the ordered plan deterministically.
7. Serialize and validate the fixed output contract.

## GhostTrace proof passports

GhostTrace explains every decision without changing the strict submission CSV:

```text
python code/main.py audit --trace-output ghosttrace.jsonl
python code/main.py trace --input output.csv --output ghosttrace.jsonl
```

Each JSONL record contains a privacy-safe identity-resolution summary, temporal state snapshots at `requested_at`, `reported_at`, and `audit_at`, accepted evidence IDs, evidence excluded for occurring after the cutoff, policy applications, the exact generated steps, and a SHA-256 provenance digest. Raw request emails and evidence contents are never copied into the trace.

LLM output is schema-checked and constrained to participant-visible candidates. It cannot override policy, temporal filtering, planning, ordering, or validation. Network, authentication, SDK, cache, malformed-response, and unsupported-vision failures fall back to deterministic rules.

## GhostOps operator-aware execution layer

The graded `output.csv` remains unchanged. A separate operational plan can be generated after any audit:

```text
python code/main.py operators --input output.csv --output operator_plan.json
```

For every finding, remediation, and verification step, the plan adds:

- an execution operator and a different independent verification operator;
- execution mode (`AUTOMATED_READ_ONLY`, `AUTOMATED_WITH_REVIEW`, or `HUMAN_APPROVAL_REQUIRED`);
- priority, risk score, SLA, and a concrete escalation condition;
- ordered `depends_on` links so data flows and restore paths are controlled before dependent records change; and
- the source evidence identifier plus a SHA-256 digest of the exact `output.csv` used to create the plan.

The plan is deterministic and validates separation of duties and dependency references. The optional local API preserves `POST /audit` for the strict challenge result and exposes `POST /audit/operational` for a combined audit result and operator plan.

## Systematic calibration workflow

`python code/main.py calibrate` runs a leakage-safe improvement gate using only the 32 participant-visible sample requests and `sample_output.csv`. It writes `evaluation/calibration_report.md` with input hashes, intent-routing coverage, status and step metrics, exact-row error analysis, and explicit acceptance gates.

This is deliberately calibration rather than fine-tuning. The 518 evaluation requests have no participant-visible labels and are never used as training truth; organizer-only data is never loaded. Improvements follow a test-first loop: add a generic regression case, make the smallest grounded rule or prompt change, run all tests and calibration gates, and reject any change that worsens an existing result.

After a final audit run, use `python code/main.py finalize`. It validates the strict output contract, runs calibration, regenerates the operator plan, and rebuilds `code.zip` in one reproducible command without making external model calls.

## Deliberate submission scope

The hackathon package excludes the prototype dashboard, RBAC, and persistent workflow modules because they do not affect the required `output.csv` contract. GhostOps operator assignment remains an optional, separately generated remediation aid. This keeps the submitted runtime focused on identity resolution, temporal evidence reconstruction, policy application, explainability, and evaluation.

## Control simulations

`python code/main.py simulate` performs deterministic, non-destructive dry runs over the complete plan. It verifies that every restore risk has a dependency-linked block and restore check, and every anonymization has an independent re-identification control. Results are written to `evaluation/control_simulation_report.md` and are enforced by `finalize`.

LLM usage reports include successful logical results, exact provider attempts, retry attempts, failed attempts, token totals, cache hits, and stage-specific deterministic fallback reasons. API keys are read only from environment variables.

## Performance

Evidence text and normalized phone digits are indexed once and reused across requests. On the supplied 518-case dataset, the offline audit phase improved from 127.5 seconds (4.1 cases/second) to 24.8 seconds (20.9 cases/second) on the development laptop while producing a byte-identical `output.csv`.
