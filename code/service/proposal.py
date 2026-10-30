"""Translate a GhostTrace passport into a review packet, never execution authority."""
import argparse
import json
from pathlib import Path

from .models import digest


def build_proposal(trace):
    targets, blockers = [], []
    if trace.get("decision") != "INCOMPLETE":
        blockers.append("Only INCOMPLETE audit cases produce remediation proposals")
    for step in trace.get("output_steps", []):
        if step["phase"] != "REMEDIATION":
            continue
        findings = [f for f in trace["output_steps"] if f["phase"] == "FINDING"
                    and (f["system_id"], f["resource_id"]) == (step["system_id"], step["resource_id"])]
        evidence = sorted({f["evidence_id"] for f in findings if f.get("evidence_id")})
        target = dict(system_id=step["system_id"], resource_id=step["resource_id"],
                      proposed_operation=step["operation"], evidence_ids=evidence,
                      source_step_no=step["step_no"], connector_mapping_required=True)
        targets.append(target)
        if not evidence:
            blockers.append(f"Step {step['step_no']}: no matching finding evidence")
        if step["operation"] not in {"DELETE_RECORD", "REDACT_RECORD"}:
            blockers.append(f"Step {step['step_no']}: executor does not support {step['operation']}")
        if step["operation"] == "REDACT_RECORD":
            blockers.append(f"Step {step['step_no']}: policy-approved redaction fields required")
    blockers.extend(["Server-approved connector/resource mapping required",
                     "Current ownership, retention obligations and authorization must be reviewed",
                     "Dependencies must be mapped and approved before contract creation"])
    return dict(schema_version="ghosttrace.review-proposal.v1", case_id=trace["case_id"],
                source_trace_digest=digest(trace), audit_at=trace.get("audit_cutoff"),
                subject_ref=trace.get("identity_resolution", {}).get("stable_subject_ref"),
                status="REVIEW_REQUIRED", executable=False, targets=targets, blockers=blockers,
                coverage=dict(scope="audit_evidence_only", live_connectors_checked=False,
                              observed_systems=sorted({s["system_id"] for s in trace.get("output_steps", [])}),
                              discovery_complete=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    matches = [json.loads(line) for line in args.traces.read_text(encoding="utf-8").splitlines()
               if line.strip()]
    matches = [t for t in matches if t.get("case_id") == args.case]
    if len(matches) != 1:
        parser.error("Expected exactly one matching case")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(build_proposal(matches[0]), indent=2) + "\n", encoding="utf-8")
    print(f"Review proposal written to {args.output}")


if __name__ == "__main__":
    main()
