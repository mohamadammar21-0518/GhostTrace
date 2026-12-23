# GhostTrace

Trace a deletion contract from verification to recovery. The [recovery drills](code/service/drill.py) exercise synthetic records and check how the service responds when data returns. The [service guide](docs/contracts-service.md) explains the contract lifecycle and release gates.

## Deletion Contracts service (release candidate)

Executable recovery drills now exercise the actual contract service: delete and restore a synthetic record, redact and restore an identifier, or remove a required retained record. Each drill verifies reopening, fresh approval, tenant isolation and audit integrity. Run from the repository root in PowerShell:

```powershell
$env:PYTHONPATH="code"
python -m service.drill --report code/evaluation/executable_drills.json
```

These three executable drills use temporary SQLite state and a synthetic memory connector. The separate 768-case `chaos` report checks plan structure; it does not execute fault injection or establish detection performance. CI runs the executable drills and fails if any expected behavior fails.

The new service in `code/service/` adds authenticated tenant-scoped contracts, approval separation, durable jobs, scoped PostgreSQL/S3 adapters, HMAC event chains, and repeated verification that reopens a case when data returns. See `docs/contracts-service.md` for setup and the exact release gates still pending. The existing portfolio console remains a synthetic, read-only demonstration, not the production API.

**Evaluation correction:** the intent scores shown below are historical development results. The previous hybrid calculation reused a batch Gemini response and was tuned on the same cases. It was not an independent run of the production hybrid path. The corrected runner invokes that path separately; a new provider-backed and independently labeled evaluation is still required. Do not use the historical 100% score as a production accuracy claim.

**Prove deletion. Detect resurrection. Assign accountable remediation.**

GhostTrace is an explainable personal-data deletion assurance system. It independently verifies whether an authorized deletion reached every relevant system, reconstructs the state that was provable at a historical audit cutoff, identifies processes that can recreate prohibited data, and produces a safe remediation and verification plan.

The project began as a solution to HackerRank Orchestrate's *Ghost Data Still Exists* challenge and has been expanded into a portfolio-grade privacy engineering system with a read-only API, temporal proof passports, accountable operator assignments, control simulations, and an interactive investigation console.

> GhostTrace uses synthetic demonstration data and is not legal advice or a compliance certification. The original auditor is read-only; the separate contracts service supports explicitly enabled, human-approved connector mutations and is not yet approved for real customer deployment.

![GhostTrace investigation walkthrough](docs/ghosttrace-demo.gif)

## Why this project is different

- **Temporal truth:** decisions use only facts visible at or before each case's `audit_at` cutoff.
- **Historical identity:** current and past emails, hashes, phones, and stable subject references are resolved together.
- **Heterogeneous evidence:** CSV, JSON, SQL, logs, text, PDFs, and screenshots become normalized resource-state facts.
- **Resurrection detection:** active synchronization and unsafe restore paths are treated as first-class privacy risks.
- **Policy-aware treatment:** delete, redact, anonymize, retain, tombstone, disable, and block are distinct outcomes.
- **Constrained AI:** Gemini or Groq can assist bounded interpretation but cannot invent resources or override policy.
- **GhostTrace passports:** every verdict can include temporal replay, evidence decisions, policy mapping, and provenance.
- **GhostOps accountability:** every action receives an executor, independent verifier, risk, SLA, dependency, and approval mode.
- **Privacy Chaos Engineering:** deterministic restore, sync, stale-replica, PII-rehydration, and re-identification faults test whether each remediation plan contains an ordered, independently verified control chain.
- **Reliable offline mode:** the complete deterministic path runs without an API key, GPU, or network connection.

## Verified results

| Measure | Result |
|---|---:|
| Public deletion-status accuracy | 32/32 (100.0%) |
| Exact public rows | 28/32 (87.5%) |
| Step precision / recall / F1 | 99.5% / 97.9% / 98.7% |
| Aligned-field accuracy | 98.1% |
| Sequence accuracy | 28/32 (87.5%) |
| Full output rows | 518 |
| GhostTrace passports | 518 |
| GhostOps assignments | 3,271 |
| Privacy chaos scenarios | 768/768 modeled control chains passed |
| Output validation problems | 0 |
| Intent benchmark | 40 labeled cases · 7 languages |
| Historical development intent benchmark | 40 labeled phrases; corrected provider rerun pending |

Four public rows remain intentionally non-exact: three expected identifiers do not occur in participant-visible evidence, and one workflow join is ambiguous between same-result candidates. GhostTrace reports the limitation instead of overfitting case IDs or fabricating links.

### Measured LLM contribution

The LLM path is evaluated separately from the 518-row audit so the offline result remains reproducible. A labeled synthetic benchmark compares the production deterministic rule boundary, Gemini-only classification, and the validated hybrid route.

| Intent mode | Accuracy | Precision | Recall | F1 |
|---|---:|---:|---:|---:|
| Deterministic only | 77.5% | 67.9% | 100.0% | 80.9% |
| Gemini only | 100.0% | 100.0% | 100.0% | 100.0% |
| Validated hybrid | 100.0% | 100.0% | 100.0% | 100.0% |

The measured run used `gemini-3.5-flash-lite`, one successful provider attempt, 1,163 input tokens, and 1,172 output tokens. The first run exposed a field-level-removal false positive at the hybrid rule boundary; that boundary was corrected, covered by a regression test, and rerun. Full methodology and language slices are in `code/evaluation/intent_benchmark_report.md`.

## Architecture

```text
Deletion request
      │
      ▼
Intent classification ── ambiguous only ──► validated LLM proposal
      │
      ▼
Current + historical identity resolution
      │
      ▼
Evidence normalization: SQL · JSON · logs · text · PDF · image
      │
      ▼
Temporal state reconstruction at audit_at
      │
      ▼
Policy engine + recreation-risk analysis
      │
      ├────────► canonical audit result
      ├────────► GhostTrace proof passport
      └────────► GhostOps operator plan
```

Read the deeper design in `docs/architecture.md` and the security boundaries in `docs/threat-model.md`.

## Quick start

Python 3.10 or newer is required. Python 3.12 is used in CI.

```text
python -m pip install -r code/requirements.txt
```

Tesseract is optional for local screenshot OCR. The default evidence parser and deterministic audit remain usable without a GPU.

### Run the full offline audit

PowerShell:

```powershell
$env:LLM_ENABLED="false"
python code\main.py audit --output output.csv
python code\main.py validate --output output.csv
```

### Generate explainability and operations artifacts

```text
python code/main.py trace --input output.csv --output ghosttrace.jsonl
python code/main.py operators --input output.csv --output operator_plan.json
python code/main.py simulate
python code/main.py chaos
```

`chaos` creates `privacy_chaos.json` and `code/evaluation/privacy_chaos_report.md`. Its score measures the completeness and ordering of modeled controls; it is not a live disaster-recovery or compliance certification.

### Run the product API and investigation console

```text
python code/export_portfolio_demo.py
python -m uvicorn api:app --app-dir code --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/` for the console and `http://127.0.0.1:8000/docs` for interactive API documentation.

### Reproduce the intent benchmark

```powershell
$env:LLM_ENABLED="true"
$env:LLM_PROVIDER="gemini"
python code\evaluation\intent_benchmark.py
```

Only the 40 synthetic phrases in `code/evaluation/intent_benchmark_cases.json` are sent to the provider. Deletion records and evidence files are never included.

### Rebuild the visual walkthrough

```powershell
python -m pip install -r code\requirements-dev.txt
python code\create_portfolio_demo.py
```

The renderer uses a local headless browser and does not upload the site or demo data.

### Run with Docker

```text
docker compose up --build
```

The container uses a read-only filesystem, read-only dataset and artifact mounts, and `LLM_ENABLED=false` by default.

## API

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Lightweight readiness state without initializing the evidence engine. |
| `GET` | `/api/summary` | Counts, status distribution, and operator summary. |
| `GET` | `/api/cases` | Bounded, filterable case list. |
| `GET` | `/api/cases/{case_id}` | Audit result, GhostTrace proof, and operator plan. |
| `POST` | `/api/audits` | Run a read-only audit for one request and return all three views. |

`POST /api/audits` never executes remediation. Its response includes an explicit non-execution notice.

## GhostTrace proof passports

Each JSONL passport contains:

- deletion-intent classification and decision route;
- current-versus-historical identity match without copying the raw email;
- temporal evidence snapshots at `requested_at`, `reported_at`, and `audit_at`;
- evidence IDs accepted into the result;
- later evidence explicitly excluded from the verdict;
- policy applications and exact canonical output steps; and
- a deterministic SHA-256 provenance digest.

## GhostOps operators

GhostOps is deliberately separate from the source-of-truth audit result. It adds operational accountability without changing the verdict:

- execution and independent verification operators;
- read-only, reviewed, or human-approved execution modes;
- priority, risk score, SLA, and escalation condition;
- dependency links that control flows and restores before record mutations;
- evidence references; and
- a digest binding the plan to its exact source output.

No destructive action is executed automatically.

## Optional LLM augmentation

The deterministic path is the default. To enable a provider explicitly:

```powershell
$env:LLM_ENABLED="true"
$env:LLM_PROVIDER="gemini"
$env:GEMINI_API_KEY="your_key"
python code\main.py gemini-check
python code\main.py eval --assert-baseline
```

`gemini-check` sends only a synthetic JSON prompt—no dataset records—and confirms the configured key, model, SDK, network path and basic response format. It works even when normal audit augmentation is disabled and reports that state as `audit_llm_enabled`. Set `LLM_ENABLED=true` separately to use Gemini during an audit. Supported providers are Gemini and Groq. Temperature is locked to zero, responses are schema-validated, and safe fallbacks are mandatory. Credentials are loaded only from environment variables or an uncommitted `.env` file.

## Quality gates

```text
python -m unittest discover -s code/tests
python code/main.py eval --assert-baseline
python code/main.py validate
python code/main.py calibrate
python code/main.py simulate
python code/export_portfolio_demo.py
python -m compileall -q code
```

CI runs the complete offline path, all tests, public calibration, output validation, sanitized demo export, and compilation checks.

## Repository map

```text
code/
  audit/                    evidence and policy engine
  llm/                      bounded Gemini and Groq clients
  tests/                    unit, adversarial, temporal, API, and control tests
  api.py                    read-only portfolio demo API
  service/                  authenticated deletion contract API and worker
  create_portfolio_demo.py  reproducible animated walkthrough renderer
  export_portfolio_demo.py  sanitized public demo exporter
  operators.py              accountable operator planning
  simulations.py            restore and re-identification control checks
docs/
  architecture.md
  threat-model.md
  portfolio-case-study.md
dataset/                    synthetic challenge dataset
```

## Responsible-use boundary

Real-world deployment still requires organization-specific legal and retention review, production connector mapping and acceptance, signed approval integration, managed secret rotation, database migrations, recovery and load testing, change-management integration, and incident procedures. The contract service is a release candidate; it is not a compliance certification.
