from __future__ import annotations

import csv
import json
from pathlib import Path


ALLOWED_STATUS = {"COMPLETE", "INCOMPLETE", "NOT_APPLICABLE"}
ALLOWED_PHASE = {"FINDING", "REMEDIATION", "VERIFICATION"}
PHASE_ORDER = {"FINDING": 0, "REMEDIATION": 1, "VERIFICATION": 2}
OPERATION_STATE = {
    "FINDING": {
        "REPORT_REMAINING_RECORD": "PRESENT",
        "REPORT_EXPOSED_PII": "PRESENT",
        "REPORT_ACTIVE_DATA_FLOW": "ACTIVE",
        "REPORT_RESTORE_RISK": "ACTIVE",
    },
    "REMEDIATION": {
        "DISABLE_DATA_FLOW": "DISABLED",
        "BLOCK_RESTORE": "BLOCKED",
        "DELETE_RECORD": "ABSENT",
        "REDACT_RECORD": "REDACTED",
        "ANONYMIZE_RECORD": "ANONYMIZED",
    },
    "VERIFICATION": {
        "VERIFY_RECORD_ABSENT": "ABSENT",
        "VERIFY_RECORD_PRESENT": "PRESENT",
        "VERIFY_RECORD_REDACTED": "REDACTED",
        "VERIFY_RECORD_ANONYMIZED": "ANONYMIZED",
        "VERIFY_DATA_FLOW_DISABLED": "DISABLED",
        "VERIFY_RESTORE_BLOCKED": "BLOCKED",
    },
}
REQUIRED_STEP_FIELDS = {
    "step_no", "phase", "system_id", "resource_id", "operation", "state", "evidence_id"
}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def validate_output(output_path: Path, request_path: Path, dataset_dir: Path) -> list[str]:
    problems: list[str] = []
    output = _rows(output_path)
    requests = _rows(request_path)
    expected_ids = sorted(row["case_id"] for row in requests)
    actual_ids = [row.get("case_id", "") for row in output]
    if actual_ids != expected_ids:
        problems.append("case IDs are missing, duplicated, or not sorted lexicographically")

    evidence_ids = {row["file_id"] for row in _rows(dataset_dir / "evidence_files.csv")}
    activity_ids = {row["activity_id"] for row in _rows(dataset_dir / "system_activity.csv")}
    audit_ids = {row["audit_id"] for row in _rows(dataset_dir / "user_audit_log.csv")}
    valid_evidence = evidence_ids | activity_ids | audit_ids

    for row in output:
        case_id = row.get("case_id", "<missing>")
        status = row.get("deletion_status")
        if status not in ALLOWED_STATUS:
            problems.append(f"{case_id}: invalid deletion_status")
        try:
            steps = json.loads(row.get("steps_json", ""))
        except json.JSONDecodeError:
            problems.append(f"{case_id}: steps_json is not valid JSON")
            continue
        if not isinstance(steps, list):
            problems.append(f"{case_id}: steps_json is not an array")
            continue
        if status == "NOT_APPLICABLE" and steps:
            problems.append(f"{case_id}: NOT_APPLICABLE must have []")
        if status == "COMPLETE" and any(step.get("phase") != "VERIFICATION" for step in steps):
            problems.append(f"{case_id}: COMPLETE may contain only verification steps")
        phase_numbers = [PHASE_ORDER.get(step.get("phase"), -1) for step in steps]
        if phase_numbers != sorted(phase_numbers):
            problems.append(f"{case_id}: phases are not ordered FINDING, REMEDIATION, VERIFICATION")
        for number, step in enumerate(steps, 1):
            if set(step) != REQUIRED_STEP_FIELDS:
                problems.append(f"{case_id}: step {number} has incorrect fields")
            if step.get("step_no") != number:
                problems.append(f"{case_id}: step numbers are not consecutive")
            if step.get("phase") not in ALLOWED_PHASE:
                problems.append(f"{case_id}: step {number} has invalid phase")
            else:
                expected_state = OPERATION_STATE[step["phase"]].get(step.get("operation"))
                if expected_state is None:
                    problems.append(f"{case_id}: step {number} has invalid operation for its phase")
                elif step.get("state") != expected_state:
                    problems.append(
                        f"{case_id}: step {number} state must be {expected_state} "
                        f"for {step.get('operation')}"
                    )
            if not isinstance(step.get("system_id"), str) or not step.get("system_id"):
                problems.append(f"{case_id}: step {number} lacks system_id")
            if not isinstance(step.get("resource_id"), str) or not step.get("resource_id"):
                problems.append(f"{case_id}: step {number} lacks resource_id")
            evidence_id = step.get("evidence_id", "")
            if step.get("phase") == "FINDING" and evidence_id not in valid_evidence:
                problems.append(f"{case_id}: finding {number} lacks valid evidence")
            if step.get("phase") in {"REMEDIATION", "VERIFICATION"} and status == "INCOMPLETE" and evidence_id:
                problems.append(f"{case_id}: future step {number} must have empty evidence_id")
            if status == "COMPLETE" and evidence_id not in valid_evidence:
                problems.append(f"{case_id}: verification {number} lacks valid evidence")
    return problems
