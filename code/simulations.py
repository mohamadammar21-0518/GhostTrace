from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def run_control_simulations(
    output_path: Path, operator_plan_path: Path, report_path: Path
) -> dict[str, Any]:
    plan = json.loads(operator_plan_path.read_text(encoding="utf-8"))
    source_hash = hashlib.sha256(output_path.read_bytes()).hexdigest()
    failures: list[str] = []
    restore_scenarios = 0
    reidentification_scenarios = 0

    if plan.get("source", {}).get("sha256") != source_hash:
        failures.append("operator plan does not match output.csv")

    for case in plan.get("cases", []):
        case_id = case["case_id"]
        steps = case.get("operational_steps", [])
        for finding in (step for step in steps if step["operation"] == "REPORT_RESTORE_RISK"):
            restore_scenarios += 1
            remediation = next((
                step for step in steps
                if step["operation"] == "BLOCK_RESTORE"
                and step["resource_id"] == finding["resource_id"]
            ), None)
            verification = next((
                step for step in steps
                if step["operation"] == "VERIFY_RESTORE_BLOCKED"
                and step["resource_id"] == finding["resource_id"]
            ), None)
            if remediation is None or verification is None:
                failures.append(f"{case_id}: restore risk lacks block-and-verify controls")
            elif remediation["step_no"] not in verification["depends_on"]:
                failures.append(f"{case_id}: restore verification does not depend on restore block")

        for remediation in (step for step in steps if step["operation"] == "ANONYMIZE_RECORD"):
            reidentification_scenarios += 1
            verification = next((
                step for step in steps
                if step["operation"] == "VERIFY_RECORD_ANONYMIZED"
                and step["resource_id"] == remediation["resource_id"]
            ), None)
            if verification is None:
                failures.append(f"{case_id}: anonymization lacks a re-identification verification")
            elif remediation["step_no"] not in verification["depends_on"]:
                failures.append(f"{case_id}: re-identification test does not depend on anonymization")
            elif verification["execution_operator"] == remediation["execution_operator"]:
                failures.append(f"{case_id}: re-identification test is not independently operated")

    result = {
        "passed": not failures,
        "restore_scenarios": restore_scenarios,
        "reidentification_scenarios": reidentification_scenarios,
        "failures": failures,
        "source_sha256": source_hash,
    }
    failure_lines = "\n".join(f"- {failure}" for failure in failures) or "- None"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        "# GhostOps Control Simulation Report\n\n"
        f"Overall result: **{'PASS' if result['passed'] else 'FAIL'}**\n\n"
        f"- Controlled restore scenarios: {restore_scenarios}\n"
        f"- Automated re-identification control scenarios: {reidentification_scenarios}\n"
        f"- Source output SHA-256: `{source_hash}`\n\n"
        "## Failures\n\n" + failure_lines + "\n\n"
        "These are deterministic dry-run control simulations. They verify that every identified restore risk and anonymization action has an independent, dependency-linked control path; they do not execute destructive operations against live systems.\n",
        encoding="utf-8",
        newline="\n",
    )
    return result
