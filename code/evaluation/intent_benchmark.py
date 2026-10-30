from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audit.engine import DeletionAuditEngine, norm
from audit.intent import explicit_deletion_intent, intent_messages, make_intent_augmenter, valid_intent
from audit.llm_stage import llm_propose_and_validate
from observability import CostAccumulator
from config import Settings, get_settings
from llm.base import Attempt, LLMClient, LLMError, Message, Usage
from llm.factory import get_llm_client


HERE = Path(__file__).resolve().parent
DEFAULT_CASES = HERE / "intent_benchmark_cases.json"
DEFAULT_REPORT = HERE / "intent_benchmark_report.md"
DEFAULT_RESULTS = HERE / "intent_benchmark_results.json"


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    required = {"case_id", "language", "category", "expected", "text"}
    if not isinstance(cases, list) or not cases:
        raise ValueError("benchmark cases must be a non-empty JSON array")
    ids: set[str] = set()
    for case in cases:
        if not isinstance(case, dict) or set(case) != required:
            raise ValueError("every benchmark case must contain exactly the required fields")
        if type(case["expected"]) is not bool or not all(isinstance(case[key], str) for key in required - {"expected"}):
            raise ValueError("invalid benchmark field type")
        if case["case_id"] in ids:
            raise ValueError(f"duplicate benchmark case: {case['case_id']}")
        ids.add(case["case_id"])
    return cases


def deterministic_prediction(text: str) -> bool:
    # Invoke exactly the deployed method without loading the evidence index.
    return DeletionAuditEngine._authorizes_deletion(DeletionAuditEngine.__new__(DeletionAuditEngine), text)


class BenchmarkPipeline:
    def __init__(self):
        self.llm_disabled = False
        self.cost = CostAccumulator()

    def record_usage(self, usage, *, cache_hit=False):
        self.cost.record(usage, cache_hit=cache_hit)

    def record_attempt(self, attempt):
        self.cost.record_attempt(attempt)

    def record_fallback(self, stage, reason):
        self.cost.record_fallback(stage, reason)


def parse_predictions(raw: str, cases: list[dict[str, Any]]) -> dict[str, bool]:
    value = json.loads(raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
    rows = value.get("predictions") if isinstance(value, dict) else None
    if not isinstance(rows, list):
        raise ValueError("response must contain a predictions array")
    expected_ids = {case["case_id"] for case in cases}
    predictions: dict[str, bool] = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"case_id", "authorizes_deletion"}:
            raise ValueError("each prediction must contain exactly case_id and authorizes_deletion")
        case_id = row["case_id"]
        prediction = row["authorizes_deletion"]
        if case_id not in expected_ids or type(prediction) is not bool or case_id in predictions:
            raise ValueError("response contains an unknown, duplicate, or invalid prediction")
        predictions[case_id] = prediction
    if set(predictions) != expected_ids:
        raise ValueError("response does not cover every benchmark case")
    return predictions


def llm_predictions(client: LLMClient, cases: list[dict[str, Any]]) -> dict[str, bool]:
    payload = [{"case_id": case["case_id"], "text": case["text"]} for case in cases]
    messages = [
        Message(
            "system",
            "Classify whether each request authorizes permanent deletion of the person's account or personal data. "
            "Deleting one field, message, attachment, address, or payment method is not account/personal-data deletion. "
            "Access, correction, export, temporary deactivation, password reset, and marketing opt-out are false. "
            "A legal-retention carveout can still authorize deletion. Return only JSON with this exact shape: "
            '{"predictions":[{"case_id":"...","authorizes_deletion":true}]}. Include every case exactly once.',
        ),
        Message("user", json.dumps(payload, ensure_ascii=False, separators=(",", ":"))),
    ]
    return parse_predictions(client.complete(messages), cases)


def metric(cases: list[dict[str, Any]], predictions: dict[str, bool]) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    errors: list[str] = []
    for case in cases:
        expected = case["expected"]
        predicted = predictions[case["case_id"]]
        if expected and predicted:
            tp += 1
        elif not expected and not predicted:
            tn += 1
        elif predicted:
            fp += 1
            errors.append(case["case_id"])
        else:
            fn += 1
            errors.append(case["case_id"])
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "accuracy": (tp + tn) / len(cases), "precision": precision, "recall": recall, "f1": f1,
        "tp": tp, "tn": tn, "fp": fp, "fn": fn, "errors": errors,
    }


def slice_accuracy(cases: list[dict[str, Any]], predictions: dict[str, bool], field: str) -> dict[str, str]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for case in cases:
        groups[case[field]].append(case)
    return {
        name: f"{sum(predictions[item['case_id']] == item['expected'] for item in items)}/{len(items)}"
        for name, items in sorted(groups.items())
    }


def render_report(result: dict[str, Any]) -> str:
    def row(name: str, item: dict[str, Any] | None) -> str:
        if item is None:
            return f"| {name} | not run | — | — | — | — |"
        return (
            f"| {name} | {item['accuracy']:.1%} | {item['precision']:.1%} | "
            f"{item['recall']:.1%} | {item['f1']:.1%} | {len(item['errors'])} |"
        )

    comparison = "\n".join([
        row("Deterministic only", result["metrics"]["deterministic"]),
        row("Gemini only", result["metrics"].get("llm")),
        row("Validated hybrid", result["metrics"].get("hybrid")),
    ])
    usage = result["provider"]
    slices = result["slices"]
    language_rows = "\n".join(
        f"| {name} | {slices['deterministic_language'][name]} | {slices.get('hybrid_language', {}).get(name, '—')} |"
        for name in slices["deterministic_language"]
    )
    return (
        "# Intent Classification Benchmark\n\n"
        "This benchmark uses synthetic, labeled regression requests spanning direct and indirect deletion, negation, "
        "field-level removal, access, correction, export, marketing opt-out, retention carveouts, and seven languages. "
        "The original 40 cases were used for tuning and are not a held-out test set. "
        "No participant labels or private user data are used.\n\n"
        "## Comparison\n\n"
        "| Mode | Accuracy | Precision | Recall | F1 | Errors |\n|---|---:|---:|---:|---:|---:|\n"
        f"{comparison}\n\n"
        "The hybrid route uses deterministic rules for explicit cases, calls the model only for ambiguous cases, "
        "validates the complete response schema, and falls back to the deterministic prediction on failure.\n\n"
        "## Language slices\n\n| Language | Deterministic | Hybrid |\n|---|---:|---:|\n"
        f"{language_rows}\n\n"
        "## Provider telemetry\n\n"
        f"- Status: {usage['status']}\n"
        f"- Provider/model: {usage.get('provider', 'none')}/{usage.get('model', 'none')}\n"
        f"- Logical calls: {usage.get('logical_calls', 0)}\n"
        f"- Provider attempts: {usage.get('attempts', 0)}\n"
        f"- Failed attempts: {usage.get('failed_attempts', 0)}\n"
        f"- Input/output tokens: {usage.get('input_tokens', 0)}/{usage.get('output_tokens', 0)}\n"
        f"- Wall time: {usage.get('latency_ms', 0)} ms\n"
        f"- Estimated cost: $0.00 (configured free-tier assumption)\n\n"
        "## Reproduce\n\n```powershell\n"
        "$env:LLM_ENABLED=\"true\"\n"
        "$env:LLM_PROVIDER=\"gemini\"\n"
        "python code\\evaluation\\intent_benchmark.py\n"
        "```\n\n"
        "The benchmark exits non-zero if the provider is unavailable unless `--allow-unavailable` is supplied. "
        "Credentials are loaded from the environment or an uncommitted `.env` file and are never written to results.\n"
    )


def run(cases: list[dict[str, Any]], client: LLMClient | None) -> dict[str, Any]:
    deterministic = {case["case_id"]: deterministic_prediction(case["text"]) for case in cases}
    result: dict[str, Any] = {
        "case_count": len(cases),
        "metrics": {"deterministic": metric(cases, deterministic)},
        "slices": {
            "deterministic_language": slice_accuracy(cases, deterministic, "language"),
            "deterministic_category": slice_accuracy(cases, deterministic, "category"),
        },
        "provider": {"status": "not_run"},
    }
    if client is None:
        return result
    started = time.perf_counter()
    llm_context, hybrid_context = BenchmarkPipeline(), BenchmarkPipeline()
    llm = {}
    for case in cases:
        value = llm_propose_and_validate(client, llm_context, None, intent_messages(case["text"]), valid_intent,
                lambda: {"authorizes_deletion": False}, stage="intent")
        llm[case["case_id"]] = value["authorizes_deletion"]
    ambiguous = {case["case_id"] for case in cases if explicit_deletion_intent(case["text"]) is None}
    augment = make_intent_augmenter(client, hybrid_context, None)
    hybrid = {case["case_id"]: augment(case["text"], deterministic[case["case_id"]]) for case in cases}
    result["metrics"].update({"llm": metric(cases, llm), "hybrid": metric(cases, hybrid)})
    result["slices"].update({
        "hybrid_language": slice_accuracy(cases, hybrid, "language"),
        "hybrid_category": slice_accuracy(cases, hybrid, "category"),
    })
    result["provider"] = {
        "status": "completed", "provider": client.provider, "model": client.model,
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "ambiguous_cases": len(ambiguous),
        "logical_calls": llm_context.cost.network_calls + hybrid_context.cost.network_calls,
        "attempts": len(llm_context.cost.attempts) + len(hybrid_context.cost.attempts),
        "failed_attempts": sum(a.outcome != "SUCCESS" for context in (llm_context, hybrid_context) for a in context.cost.attempts),
        "input_tokens": sum(u.input_tokens for context in (llm_context, hybrid_context) for u in context.cost.usages),
        "output_tokens": sum(u.output_tokens for context in (llm_context, hybrid_context) for u in context.cost.usages),
        "fallbacks_by_mode": {"llm": dict(llm_context.cost.fallbacks), "hybrid": dict(hybrid_context.cost.fallbacks)},
    }
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Compare deterministic, Gemini, and validated-hybrid intent classification.")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS)
    parser.add_argument("--offline", action="store_true", help="Evaluate the deterministic baseline without a provider call.")
    parser.add_argument("--allow-unavailable", action="store_true")
    args = parser.parse_args(argv)
    cases = load_cases(args.cases)
    usages: list[Usage] = []
    attempts: list[Attempt] = []
    client = None
    if not args.offline:
        settings = get_settings()
        enabled = Settings(**{**settings.__dict__, "llm_enabled": True})
        client = get_llm_client(enabled, on_usage=usages.append, on_attempt=attempts.append)
        if client is None and not args.allow_unavailable:
            raise SystemExit("Configured LLM provider is unavailable")
    try:
        result = run(cases, client)
    except (LLMError, ValueError, json.JSONDecodeError) as exc:
        if not args.allow_unavailable:
            raise SystemExit(f"Intent benchmark provider run failed: {type(exc).__name__}") from exc
        result = run(cases, None)
        result["provider"] = {"status": f"unavailable:{type(exc).__name__}"}
    provider = result["provider"]
    fallback_telemetry = {
        "logical_calls": len(usages), "attempts": len(attempts),
        "failed_attempts": sum(item.outcome != "SUCCESS" for item in attempts),
        "input_tokens": sum(item.input_tokens for item in usages),
        "output_tokens": sum(item.output_tokens for item in usages),
    }
    for key, value in fallback_telemetry.items():
        provider.setdefault(key, value)
    args.results.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    args.report.write_text(render_report(result), encoding="utf-8", newline="\n")
    print(render_report(result))


if __name__ == "__main__":
    main()
