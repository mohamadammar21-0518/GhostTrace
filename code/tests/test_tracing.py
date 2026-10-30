from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from audit.engine import DeletionAuditEngine, read_csv
from audit.tracing import build_ghosttrace, write_ghosttraces


class GhostTraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.engine = DeletionAuditEngine(REPO_ROOT / "dataset")
        cls.request = next(
            row for row in read_csv(REPO_ROOT / "dataset" / "sample_deletion_requests.csv")
            if row["case_id"] == "case_04"
        )
        cls.result = cls.engine.audit(cls.request)

    def test_trace_is_deterministic_and_does_not_expose_request_email(self) -> None:
        first = build_ghosttrace(self.engine, self.request, self.result)
        second = build_ghosttrace(self.engine, self.request, self.result)
        self.assertEqual(first, second)
        serialized = json.dumps(first, ensure_ascii=False)
        self.assertNotIn(self.request["email"], serialized)
        self.assertEqual(64, len(first["provenance_sha256"]))

    def test_temporal_replay_has_three_bounded_snapshots(self) -> None:
        trace = build_ghosttrace(self.engine, self.request, self.result)
        replay = trace["temporal_replay"]
        self.assertEqual(["requested_at", "reported_at", "audit_at"], [item["label"] for item in replay])
        for snapshot in replay:
            cutoff = datetime.fromisoformat(snapshot["cutoff"].replace("Z", "+00:00"))
            for resource in snapshot["resources"]:
                observed = datetime.fromisoformat(resource["observed_at"].replace("Z", "+00:00"))
                self.assertLessEqual(observed, cutoff)

    def test_evidence_after_audit_is_explicitly_excluded(self) -> None:
        trace = build_ghosttrace(self.engine, self.request, self.result)
        cutoff = datetime.fromisoformat(trace["audit_cutoff"].replace("Z", "+00:00"))
        for item in trace["excluded_after_audit_at"]:
            observed = datetime.fromisoformat(item["observed_at"].replace("Z", "+00:00"))
            self.assertGreater(observed, cutoff)
            self.assertEqual("observed after audit_at", item["reason"])

    def test_jsonl_writer_sorts_cases_and_writes_one_trace_per_request(self) -> None:
        requests = read_csv(REPO_ROOT / "dataset" / "sample_deletion_requests.csv")[:2]
        results = [self.engine.audit(request) for request in reversed(requests)]
        with tempfile.TemporaryDirectory(prefix=".test-trace-", dir=REPO_ROOT) as temporary:
            path = Path(temporary) / "trace.jsonl"
            write_ghosttraces(self.engine, requests, results, path)
            traces = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(2, len(traces))
        self.assertEqual(sorted(request["case_id"] for request in requests), [item["case_id"] for item in traces])


if __name__ == "__main__":
    unittest.main()
