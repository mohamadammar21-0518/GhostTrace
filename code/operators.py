from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "ghostops.operator-plan.v1"


@dataclass(frozen=True)
class OperatorPolicy:
    execution_operator: str
    verification_operator: str
    execution_mode: str
    priority: str
    risk_score: int
    sla_minutes: int
    escalation_condition: str


OPERATOR_POLICIES: dict[str, OperatorPolicy] = {
    "REPORT_REMAINING_RECORD": OperatorPolicy(
        "Privacy Audit Agent", "Privacy Officer", "AUTOMATED_READ_ONLY", "HIGH", 85, 15,
        "The record cannot be linked to a participant-visible evidence item.",
    ),
    "REPORT_EXPOSED_PII": OperatorPolicy(
        "PII Detection Agent", "Data Protection Officer", "AUTOMATED_READ_ONLY", "CRITICAL", 90, 15,
        "Direct identifiers remain exposed or the required redaction scope is unclear.",
    ),
    "REPORT_ACTIVE_DATA_FLOW": OperatorPolicy(
        "Integration Discovery Agent", "Platform SRE", "AUTOMATED_READ_ONLY", "CRITICAL", 95, 10,
        "An active connector can copy or recreate prohibited personal data.",
    ),
    "REPORT_RESTORE_RISK": OperatorPolicy(
        "Backup Risk Agent", "Disaster Recovery Lead", "AUTOMATED_READ_ONLY", "CRITICAL", 98, 10,
        "A backup or restore path can recreate prohibited personal data.",
    ),
    "DISABLE_DATA_FLOW": OperatorPolicy(
        "Integration Operations", "Platform SRE", "HUMAN_APPROVAL_REQUIRED", "CRITICAL", 95, 30,
        "The connector remains active, restarts automatically, or has dependent downstream copies.",
    ),
    "BLOCK_RESTORE": OperatorPolicy(
        "Backup Administrator", "Privacy Officer", "HUMAN_APPROVAL_REQUIRED", "CRITICAL", 98, 30,
        "The affected backup remains restorable or the block would affect unrelated recovery obligations.",
    ),
    "DELETE_RECORD": OperatorPolicy(
        "Owning System Operator", "Independent Audit Agent", "HUMAN_APPROVAL_REQUIRED", "HIGH", 85, 60,
        "Deletion fails, the record is recreated, or retention policy conflicts with deletion.",
    ),
    "REDACT_RECORD": OperatorPolicy(
        "Data Steward", "PII Verification Agent", "AUTOMATED_WITH_REVIEW", "HIGH", 82, 60,
        "Any prohibited direct identifier remains after redaction.",
    ),
    "ANONYMIZE_RECORD": OperatorPolicy(
        "Analytics Engineer", "Re-identification Test Agent", "AUTOMATED_WITH_REVIEW", "HIGH", 80, 90,
        "The record can still be linked through current, historical, or derived identifiers.",
    ),
    "VERIFY_RECORD_ABSENT": OperatorPolicy(
        "Independent Audit Agent", "Privacy Officer", "AUTOMATED_WITH_REVIEW", "MEDIUM", 70, 30,
        "The record remains visible or reappears after the remediation window.",
    ),
    "VERIFY_RECORD_PRESENT": OperatorPolicy(
        "Retention Control Agent", "Compliance Officer", "AUTOMATED_WITH_REVIEW", "MEDIUM", 60, 30,
        "A policy-required retained record is missing or has been over-deleted.",
    ),
    "VERIFY_RECORD_REDACTED": OperatorPolicy(
        "PII Verification Agent", "Data Protection Officer", "AUTOMATED_WITH_REVIEW", "HIGH", 78, 30,
        "Any prohibited identifier remains detectable in the retained record.",
    ),
    "VERIFY_RECORD_ANONYMIZED": OperatorPolicy(
        "Re-identification Test Agent", "Analytics Governance Lead", "AUTOMATED_WITH_REVIEW", "HIGH", 76, 45,
        "Linkage succeeds against current or historical subject identifiers.",
    ),
    "VERIFY_DATA_FLOW_DISABLED": OperatorPolicy(
        "Integration Monitor", "Platform SRE", "AUTOMATED_WITH_REVIEW", "CRITICAL", 90, 30,
        "New events traverse the connector or the connector returns to an active state.",
    ),
    "VERIFY_RESTORE_BLOCKED": OperatorPolicy(
        "Restore Simulation Agent", "Disaster Recovery Lead", "HUMAN_APPROVAL_REQUIRED", "CRITICAL", 95, 60,
        "A controlled restore can recreate the affected subject's prohibited data.",
    ),
}


REMEDIATION_TO_VERIFICATION = {
    "DISABLE_DATA_FLOW": "VERIFY_DATA_FLOW_DISABLED",
    "BLOCK_RESTORE": "VERIFY_RESTORE_BLOCKED",
    "DELETE_RECORD": "VERIFY_RECORD_ABSENT",
    "REDACT_RECORD": "VERIFY_RECORD_REDACTED",
    "ANONYMIZE_RECORD": "VERIFY_RECORD_ANONYMIZED",
}


def _dependencies(steps: list[dict[str, Any]], index: int) -> list[int]:
    step = steps[index]
    prior = steps[:index]
    operation = step["operation"]
    dependencies: set[int] = set()

    if step["phase"] == "REMEDIATION":
        dependencies.update(
            item["step_no"]
            for item in prior
            if item["phase"] == "FINDING"
            and item["system_id"] == step["system_id"]
            and item["resource_id"] == step["resource_id"]
        )
        if operation in {"DELETE_RECORD", "REDACT_RECORD", "ANONYMIZE_RECORD"}:
            dependencies.update(
                item["step_no"]
                for item in prior
                if item["phase"] == "REMEDIATION"
                and item["operation"] in {"DISABLE_DATA_FLOW", "BLOCK_RESTORE"}
            )

    if step["phase"] == "VERIFICATION":
        expected = {
            remediation: verification
            for remediation, verification in REMEDIATION_TO_VERIFICATION.items()
            if verification == operation
        }
        dependencies.update(
            item["step_no"]
            for item in prior
            if item["phase"] == "REMEDIATION"
            and item["operation"] in expected
            and item["system_id"] == step["system_id"]
            and item["resource_id"] == step["resource_id"]
        )

    return sorted(dependencies)


def build_case_operator_plan(case_id: str, deletion_status: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    operational_steps: list[dict[str, Any]] = []
    for index, step in enumerate(steps):
        operation = str(step["operation"])
        try:
            policy = OPERATOR_POLICIES[operation]
        except KeyError as exc:
            raise ValueError(f"{case_id}: unsupported operation {operation!r}") from exc
        operational_steps.append(
            {
                "step_no": int(step["step_no"]),
                "phase": str(step["phase"]),
                "system_id": str(step["system_id"]),
                "resource_id": str(step["resource_id"]),
                "operation": operation,
                **asdict(policy),
                "depends_on": _dependencies(steps, index),
                "source_evidence_id": str(step.get("evidence_id", "")),
            }
        )

    return {
        "case_id": case_id,
        "deletion_status": deletion_status,
        "risk_score": max((item["risk_score"] for item in operational_steps), default=0),
        "needs_human_approval": any(
            item["execution_mode"] == "HUMAN_APPROVAL_REQUIRED" for item in operational_steps
        ),
        "operational_steps": operational_steps,
    }


def build_operator_plan(output_path: Path) -> dict[str, Any]:
    raw = output_path.read_bytes()
    with output_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))

    cases = []
    for row in rows:
        try:
            steps = json.loads(row["steps_json"])
        except (KeyError, json.JSONDecodeError) as exc:
            raise ValueError(f"{row.get('case_id', '<missing>')}: invalid steps_json") from exc
        if not isinstance(steps, list):
            raise ValueError(f"{row.get('case_id', '<missing>')}: steps_json must be an array")
        cases.append(build_case_operator_plan(row["case_id"], row["deletion_status"], steps))

    operational_steps = [step for case in cases for step in case["operational_steps"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "source": {
            "file": output_path.name,
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
        "summary": {
            "case_count": len(cases),
            "operational_step_count": len(operational_steps),
            "human_approval_case_count": sum(case["needs_human_approval"] for case in cases),
            "priority_counts": dict(sorted(Counter(step["priority"] for step in operational_steps).items())),
            "execution_operator_counts": dict(
                sorted(Counter(step["execution_operator"] for step in operational_steps).items())
            ),
        },
        "cases": cases,
    }


def validate_operator_plan(plan: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if plan.get("schema_version") != SCHEMA_VERSION:
        problems.append("invalid operator-plan schema version")
    cases = plan.get("cases")
    if not isinstance(cases, list):
        return [*problems, "cases must be an array"]

    seen_cases: set[str] = set()
    for case in cases:
        case_id = str(case.get("case_id", "<missing>"))
        if case_id in seen_cases:
            problems.append(f"{case_id}: duplicate case")
        seen_cases.add(case_id)
        steps = case.get("operational_steps")
        if not isinstance(steps, list):
            problems.append(f"{case_id}: operational_steps must be an array")
            continue
        for expected_number, step in enumerate(steps, 1):
            if step.get("step_no") != expected_number:
                problems.append(f"{case_id}: operator steps are not consecutive")
            operation = step.get("operation")
            if operation not in OPERATOR_POLICIES:
                problems.append(f"{case_id}: unsupported operation {operation!r}")
            if step.get("execution_operator") == step.get("verification_operator"):
                problems.append(f"{case_id}: step {expected_number} violates separation of duties")
            dependencies = step.get("depends_on")
            if not isinstance(dependencies, list) or any(
                not isinstance(value, int) or value < 1 or value >= expected_number
                for value in dependencies
            ):
                problems.append(f"{case_id}: step {expected_number} has invalid dependencies")
    return problems


def write_operator_plan(output_path: Path, destination: Path) -> dict[str, Any]:
    plan = build_operator_plan(output_path)
    problems = validate_operator_plan(plan)
    if problems:
        raise ValueError("Invalid operator plan:\n- " + "\n- ".join(problems))
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return plan
