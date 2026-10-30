from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from api import ArtifactStore
from config import REPO_ROOT


FEATURES = (
    "REPORT_RESTORE_RISK",
    "REPORT_ACTIVE_DATA_FLOW",
    "REPORT_EXPOSED_PII",
    "REPORT_REMAINING_RECORD",
)


def select_demo_cases(store: ArtifactStore, limit: int = 6) -> list[str]:
    selected: list[str] = []
    for operation in FEATURES:
        candidate = next((
            case_id for case_id in sorted(store.results)
            if case_id not in selected
            and any(step["operation"] == operation for step in store.results[case_id]["steps"])
        ), None)
        if candidate:
            selected.append(candidate)
    for status in ("COMPLETE", "NOT_APPLICABLE", "INCOMPLETE"):
        candidate = next((
            case_id for case_id in sorted(store.results)
            if case_id not in selected and store.results[case_id]["deletion_status"] == status
        ), None)
        if candidate:
            selected.append(candidate)
    return selected[:limit]


def sanitized_case(store: ArtifactStore, case_id: str) -> dict[str, Any]:
    bundle = store.case(case_id)
    if bundle is None:
        raise KeyError(case_id)
    trace = bundle["ghosttrace"] or {}
    identity = dict(trace.get("identity_resolution", {}))
    identity.pop("stable_subject_ref", None)
    return {
        "case_id": case_id,
        "decision": bundle["result"]["deletion_status"],
        "steps": bundle["result"]["steps"],
        "risk_score": (bundle["operator_plan"] or {}).get("risk_score", 0),
        "needs_human_approval": (bundle["operator_plan"] or {}).get("needs_human_approval", False),
        "operators": (bundle["operator_plan"] or {}).get("operational_steps", []),
        "identity_resolution": identity,
        "intent": trace.get("intent", {}),
        "temporal_replay": trace.get("temporal_replay", []),
        "excluded_after_audit_at": trace.get("excluded_after_audit_at", []),
        "policy_applications": trace.get("policy_applications", []),
        "provenance_sha256": trace.get("provenance_sha256", ""),
    }


def export(destination: Path) -> dict[str, Any]:
    store = ArtifactStore()
    case_ids = select_demo_cases(store)
    payload = {
        "product": "GhostTrace",
        "tagline": "Prove deletion. Detect resurrection. Assign accountable remediation.",
        "summary": store.summary(),
        "evaluation": {
            "public_cases": 32,
            "status_accuracy": 1.0,
            "exact_rows": 28,
            "step_precision": 0.995,
            "step_recall": 0.979,
            "step_f1": 0.987,
            "field_accuracy": 0.981,
            "tests_passed": 63,
        },
        "cases": [sanitized_case(store, case_id) for case_id in case_ids],
        "notice": "All displayed people and identifiers are synthetic. No destructive actions are executed.",
    }
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return payload


if __name__ == "__main__":
    target = REPO_ROOT / "portfolio-site" / "dist" / "data" / "demo.json"
    result = export(target)
    print(f"Wrote {len(result['cases'])} sanitized demo cases to {target}")
