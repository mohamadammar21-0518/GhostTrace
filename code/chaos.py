from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "ghosttrace.privacy-chaos.v1"
SCENARIOS = {
    "REPORT_ACTIVE_DATA_FLOW": ("SYNC_REPLAY", "DISABLE_DATA_FLOW", "VERIFY_DATA_FLOW_DISABLED"),
    "REPORT_RESTORE_RISK": ("BACKUP_RESTORE", "BLOCK_RESTORE", "VERIFY_RESTORE_BLOCKED"),
    "DELETE_RECORD": ("STALE_REPLICA_RESURRECTION", "DELETE_RECORD", "VERIFY_RECORD_ABSENT"),
    "REDACT_RECORD": ("PII_REHYDRATION", "REDACT_RECORD", "VERIFY_RECORD_REDACTED"),
    "ANONYMIZE_RECORD": ("LINKAGE_REIDENTIFICATION", "ANONYMIZE_RECORD", "VERIFY_RECORD_ANONYMIZED"),
}


def _scenario_id(case_id: str, kind: str, system_id: str, resource_id: str) -> str:
    value = "|".join((case_id, kind, system_id, resource_id)).encode("utf-8")
    return "chaos_" + hashlib.sha256(value).hexdigest()[:16]


def build_privacy_chaos_campaign(operator_plan: dict[str, Any]) -> dict[str, Any]:
    scenarios: list[dict[str, Any]] = []
    for case in operator_plan.get("cases", []):
        steps = case.get("operational_steps", [])
        for trigger in steps:
            mapping = SCENARIOS.get(trigger.get("operation"))
            if mapping is None:
                continue
            kind, containment_operation, verification_operation = mapping
            system_id = trigger["system_id"]
            resource_id = trigger["resource_id"]
            containment = next((step for step in steps if step["operation"] == containment_operation
                                and step["system_id"] == system_id and step["resource_id"] == resource_id), None)
            verification = next((step for step in steps if step["operation"] == verification_operation
                                 and step["system_id"] == system_id and step["resource_id"] == resource_id), None)
            # A remediation trigger is itself the containment step. Findings must locate a later one.
            if trigger["operation"] == containment_operation:
                containment = trigger
            controls = {
                "containment_present": containment is not None,
                "verification_present": verification is not None,
                "ordered": bool(containment and verification and
                                containment["step_no"] < verification["step_no"] and
                                containment["step_no"] in verification.get("depends_on", [])),
                "independent_verifier": bool(containment and verification and
                                             containment["execution_operator"] != verification["execution_operator"]),
            }
            scenarios.append({
                "scenario_id": _scenario_id(case["case_id"], kind, system_id, resource_id),
                "case_id": case["case_id"],
                "fault": kind,
                "system_id": system_id,
                "resource_id": resource_id,
                "injection_mode": "SYNTHETIC_DRY_RUN",
                "expected_containment": containment_operation,
                "expected_verification": verification_operation,
                "controls": controls,
                "survives_injection": all(controls.values()),
            })
    passed = sum(item["survives_injection"] for item in scenarios)
    return {
        "schema_version": SCHEMA_VERSION,
        "source_sha256": operator_plan.get("source", {}).get("sha256", ""),
        "summary": {
            "scenario_count": len(scenarios),
            "passed": passed,
            "failed": len(scenarios) - passed,
            "resilience_score": round((passed / len(scenarios) * 100), 2) if scenarios else 100.0,
            "fault_counts": dict(sorted(Counter(item["fault"] for item in scenarios).items())),
        },
        "scenarios": scenarios,
    }


def write_privacy_chaos_campaign(operator_plan_path: Path, json_path: Path, report_path: Path) -> dict[str, Any]:
    plan = json.loads(operator_plan_path.read_text(encoding="utf-8"))
    campaign = build_privacy_chaos_campaign(plan)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(campaign, indent=2) + "\n", encoding="utf-8", newline="\n")
    summary = campaign["summary"]
    failures = [item for item in campaign["scenarios"] if not item["survives_injection"]]
    failure_lines = "\n".join(
        f"- `{item['scenario_id']}` {item['case_id']} / {item['fault']} / "
        f"{item['system_id']}:{item['resource_id']}" for item in failures
    ) or "- None"
    counts = "\n".join(f"- {name}: {count}" for name, count in summary["fault_counts"].items()) or "- None"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        "# GhostTrace Privacy Chaos Report\n\n"
        "This deterministic campaign injects modeled resurrection and re-identification faults into the operational plan. "
        "It does not touch live systems or prove production recovery behavior.\n\n"
        f"- Scenarios: {summary['scenario_count']}\n"
        f"- Passed: {summary['passed']}\n"
        f"- Failed: {summary['failed']}\n"
        f"- Plan resilience score: **{summary['resilience_score']:.2f}%**\n\n"
        "## Fault coverage\n\n" + counts + "\n\n"
        "## Failed control chains\n\n" + failure_lines + "\n",
        encoding="utf-8", newline="\n",
    )
    return campaign
