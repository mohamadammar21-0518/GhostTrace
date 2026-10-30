from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .engine import DeletionAuditEngine, Observation, parse_time, norm
from .intent import explicit_deletion_intent


def _fingerprint(value: str) -> str:
    """Return a stable, non-reversible display identifier for sensitive values."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _observation(item: Observation) -> dict[str, str]:
    return {
        "system_id": item.system_id,
        "resource_id": item.resource_id,
        "category": item.category,
        "state": item.state,
        "evidence_id": item.evidence_id,
        "observed_at": _iso(item.observed_at),
    }


def _snapshot(
    engine: DeletionAuditEngine,
    subject,
    requested_at: datetime,
    cutoff: datetime,
    label: str,
) -> dict[str, Any]:
    observations = engine.evidence.for_subject(subject, cutoff, not_before=requested_at)
    ordered = sorted(observations, key=lambda item: (item.system_id, item.resource_id))
    return {
        "label": label,
        "cutoff": _iso(cutoff),
        "resource_count": len(ordered),
        "state_counts": dict(sorted(Counter(item.state for item in ordered).items())),
        "resources": [_observation(item) for item in ordered],
    }


def build_ghosttrace(
    engine: DeletionAuditEngine,
    request: dict[str, str],
    result: dict[str, str],
) -> dict[str, Any]:
    """Build an explainability sidecar without changing the graded CSV contract."""
    intent = explicit_deletion_intent(request["request_text"])
    authorized = result["deletion_status"] != "NOT_APPLICABLE"
    trace: dict[str, Any] = {
        "trace_version": "1.0",
        "case_id": request["case_id"],
        "decision": result["deletion_status"],
        "intent": {
            "authorizes_deletion": authorized,
            "deterministic_classification": (
                "DELETION" if intent is True else "NON_DELETION" if intent is False else "AMBIGUOUS"
            ),
            "decision_route": "explicit_rule" if intent is not None else "validated_augmentation_or_fallback",
        },
        "audit_cutoff": request["audit_at"],
        "reported_status_is_claim_only": True,
        "output_steps": json.loads(result["steps_json"]),
    }
    if not authorized:
        trace["identity_resolution"] = {"performed": False, "reason": "request does not authorize deletion"}
        trace["temporal_replay"] = []
        trace["accepted_evidence_ids"] = []
        trace["excluded_after_audit_at"] = []
        trace["policy_applications"] = []
    else:
        subject = engine.identities.resolve(request["email"])
        requested_at = parse_time(request["requested_at"])
        reported_at = parse_time(request["reported_at"])
        audit_at = parse_time(request["audit_at"])
        email_key = norm(request["email"])
        trace["identity_resolution"] = {
            "performed": True,
            "stable_subject_ref": subject.user_id,
            "request_email_match": "current" if email_key in engine.identities.current_emails else "historical",
            "request_email_fingerprint": _fingerprint(email_key),
            "identifier_counts": {
                "names": len(subject.names),
                "emails": len(subject.emails),
                "phones": len(subject.phones),
                "email_hashes": len(subject.hashes),
            },
        }
        trace["temporal_replay"] = [
            _snapshot(engine, subject, requested_at, requested_at, "requested_at"),
            _snapshot(engine, subject, requested_at, reported_at, "reported_at"),
            _snapshot(engine, subject, requested_at, audit_at, "audit_at"),
        ]
        accepted = sorted(
            {step["evidence_id"] for step in trace["output_steps"] if step.get("evidence_id")}
        )
        trace["accepted_evidence_ids"] = accepted
        future = engine.evidence.for_subject(
            subject, datetime.max.replace(tzinfo=timezone.utc), not_before=audit_at
        )
        trace["excluded_after_audit_at"] = [
            {**_observation(item), "reason": "observed after audit_at"}
            for item in sorted(future, key=lambda value: (value.observed_at, value.system_id, value.resource_id))
            if item.observed_at > audit_at
        ]
        findings = {
            (step["system_id"], step["resource_id"]): step
            for step in trace["output_steps"] if step["phase"] == "FINDING"
        }
        trace["policy_applications"] = []
        for step in trace["output_steps"]:
            if step["phase"] != "VERIFICATION":
                continue
            key = (step["system_id"], step["resource_id"])
            trace["policy_applications"].append(
                {
                    "system_id": step["system_id"],
                    "resource_id": step["resource_id"],
                    "required_final_state": step["state"],
                    "result_at_audit": "VIOLATION" if key in findings else "COMPLIANT_OR_REQUIRED_CHECK",
                    "finding_evidence_id": findings.get(key, {}).get("evidence_id", ""),
                }
            )

    canonical = json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    trace["provenance_sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return trace


def write_ghosttraces(
    engine: DeletionAuditEngine,
    requests: list[dict[str, str]],
    results: list[dict[str, str]],
    output_path: Path,
) -> None:
    by_case = {result["case_id"]: result for result in results}
    traces = [build_ghosttrace(engine, request, by_case[request["case_id"]]) for request in requests]
    traces.sort(key=lambda item: item["case_id"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as handle:
        for trace in traces:
            handle.write(json.dumps(trace, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
