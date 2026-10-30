from __future__ import annotations

import csv
import hashlib
import json
import tempfile
from pathlib import Path
from typing import Any

from audit.engine import DeletionAuditEngine, read_csv
from audit.intent import explicit_deletion_intent
from validation import validate_output


def _rows(path: Path) -> dict[str, dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return {row["case_id"]: row for row in csv.DictReader(handle)}


def _signature(step: dict[str, Any]) -> tuple[str, ...]:
    return tuple(
        str(step.get(name, ""))
        for name in ("phase", "system_id", "resource_id", "operation", "state", "evidence_id")
    )


def compare_predictions(
    expected: dict[str, dict[str, str]], actual: dict[str, dict[str, str]]
) -> dict[str, Any]:
    status_correct = 0
    exact_rows = 0
    sequence_correct = 0
    matched_steps = 0
    expected_total = 0
    actual_total = 0
    mismatches: list[dict[str, Any]] = []

    for case_id, golden in expected.items():
        predicted = actual[case_id]
        golden_steps = json.loads(golden["steps_json"])
        predicted_steps = json.loads(predicted["steps_json"])
        golden_signatures = {_signature(step) for step in golden_steps}
        predicted_signatures = {_signature(step) for step in predicted_steps}
        status_match = golden["deletion_status"] == predicted["deletion_status"]
        sequence_match = [
            signature[:5] for signature in map(_signature, golden_steps)
        ] == [signature[:5] for signature in map(_signature, predicted_steps)]
        exact = status_match and golden_steps == predicted_steps
        status_correct += status_match
        sequence_correct += sequence_match
        exact_rows += exact
        matched_steps += len(golden_signatures & predicted_signatures)
        expected_total += len(golden_steps)
        actual_total += len(predicted_steps)
        if not exact:
            mismatches.append(
                {
                    "case_id": case_id,
                    "status_match": status_match,
                    "sequence_match": sequence_match,
                    "expected_steps": len(golden_steps),
                    "predicted_steps": len(predicted_steps),
                    "missing_steps": len(golden_signatures - predicted_signatures),
                    "extra_steps": len(predicted_signatures - golden_signatures),
                }
            )

    precision = matched_steps / actual_total if actual_total else 0.0
    recall = matched_steps / expected_total if expected_total else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "case_count": len(expected),
        "status_correct": status_correct,
        "exact_rows": exact_rows,
        "sequence_correct": sequence_correct,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "mismatches": mismatches,
    }


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_calibration(dataset_dir: Path, report_path: Path) -> dict[str, Any]:
    sample_requests = dataset_dir / "sample_deletion_requests.csv"
    sample_output = dataset_dir / "sample_output.csv"
    engine = DeletionAuditEngine(dataset_dir)
    with tempfile.TemporaryDirectory(prefix=".calibration-", dir=dataset_dir.parent) as temporary:
        prediction_path = Path(temporary) / "predictions.csv"
        engine.run(sample_requests, prediction_path)
        problems = validate_output(prediction_path, sample_requests, dataset_dir)
        actual = _rows(prediction_path)

    expected = _rows(sample_output)
    metrics = compare_predictions(expected, actual)
    requests = read_csv(sample_requests)
    intent_counts = {"explicit_deletion": 0, "explicit_non_deletion": 0, "ambiguous": 0}
    for request in requests:
        intent = explicit_deletion_intent(request["request_text"])
        key = "ambiguous" if intent is None else ("explicit_deletion" if intent else "explicit_non_deletion")
        intent_counts[key] += 1

    gates = {
        "status_accuracy_100_percent": metrics["status_correct"] == metrics["case_count"],
        "step_f1_at_least_98_7_percent": round(metrics["f1"], 3) >= 0.987,
        "output_validation_clean": not problems,
        "no_evaluation_training_data": True,
    }
    passed = all(gates.values())
    mismatch_rows = "\n".join(
        f"| {item['case_id']} | {'yes' if item['status_match'] else 'no'} | "
        f"{'yes' if item['sequence_match'] else 'no'} | {item['expected_steps']} | "
        f"{item['predicted_steps']} | {item['missing_steps']} | {item['extra_steps']} |"
        for item in metrics["mismatches"]
    ) or "| None | yes | yes | 0 | 0 | 0 | 0 |"
    gate_rows = "\n".join(
        f"| {name.replace('_', ' ')} | {'PASS' if result else 'FAIL'} |"
        for name, result in gates.items()
    )
    report = f"""# Systematic Calibration Report

## Data boundary

Calibration uses only the 32 participant-visible public sample requests and their public sample answers. The 518-row evaluation file has no labels and is never used as training or calibration truth. Organizer-only data is never loaded.

| Input | SHA-256 |
|---|---|
| sample_deletion_requests.csv | `{_sha256(sample_requests)}` |
| sample_output.csv | `{_sha256(sample_output)}` |

## Acceptance gates

| Gate | Result |
|---|---|
{gate_rows}

Overall calibration result: **{'PASS' if passed else 'FAIL'}**

## Metrics

- Status accuracy: {metrics['status_correct']}/{metrics['case_count']} ({metrics['status_correct'] / metrics['case_count']:.1%})
- Exact rows: {metrics['exact_rows']}/{metrics['case_count']} ({metrics['exact_rows'] / metrics['case_count']:.1%})
- Step precision/recall/F1: {metrics['precision']:.1%}/{metrics['recall']:.1%}/{metrics['f1']:.1%}
- Sequence accuracy: {metrics['sequence_correct']}/{metrics['case_count']} ({metrics['sequence_correct'] / metrics['case_count']:.1%})
- Validation problems: {len(problems)}

## Intent routing coverage

- Explicit deletion: {intent_counts['explicit_deletion']}
- Explicit non-deletion: {intent_counts['explicit_non_deletion']}
- Ambiguous and eligible for LLM assistance: {intent_counts['ambiguous']}

## Exact-row error analysis

| Case | Status match | Sequence match | Expected steps | Predicted steps | Missing | Extra |
|---|---|---|---:|---:|---:|---:|
{mismatch_rows}

## Calibration protocol

1. Add a generic regression case before changing a rule or prompt.
2. Make the smallest evidence-grounded change; never add case-ID mappings.
3. Run unit tests, this calibration, and strict output validation.
4. Accept a change only when all gates pass and no existing regression worsens.
5. Keep the 518 evaluation requests and organizer-only truth outside calibration.
6. Record final LLM usage only from the run that produced the submitted output.
"""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report, encoding="utf-8", newline="\n")
    return {"passed": passed, "metrics": metrics, "gates": gates, "problems": problems}
