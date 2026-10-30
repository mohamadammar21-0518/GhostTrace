from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError


CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from api import ArtifactStore, AuditRequest
from export_portfolio_demo import export, select_demo_cases


class PortfolioApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.store = ArtifactStore(REPO_ROOT)

    def test_artifact_store_exposes_validated_read_only_summary(self) -> None:
        summary = self.store.summary()
        self.assertEqual(518, summary["case_count"])
        self.assertEqual(518, summary["trace_count"])
        self.assertTrue(summary["read_only"])

    def test_case_listing_is_sorted_bounded_and_filterable(self) -> None:
        page = self.store.list_cases(status="INCOMPLETE", limit=5)
        self.assertLessEqual(len(page["items"]), 5)
        self.assertEqual(sorted(item["case_id"] for item in page["items"]), [item["case_id"] for item in page["items"]])
        self.assertTrue(all(item["deletion_status"] == "INCOMPLETE" for item in page["items"]))

    def test_case_bundle_contains_proof_and_operator_plan(self) -> None:
        case_id = select_demo_cases(self.store, 1)[0]
        bundle = self.store.case(case_id)
        self.assertIsNotNone(bundle["ghosttrace"])
        self.assertIsNotNone(bundle["operator_plan"])
        self.assertNotIn("@", json.dumps(bundle["ghosttrace"], ensure_ascii=False))

    def test_audit_request_rejects_an_impossible_timeline(self) -> None:
        with self.assertRaises(ValidationError):
            AuditRequest(
                case_id="portfolio_test",
                email="synthetic@example.test",
                requested_at="2026-01-03T00:00:00Z",
                reported_status="COMPLETE",
                reported_at="2026-01-04T00:00:00Z",
                audit_at="2026-01-02T00:00:00Z",
                request_text="Delete my account.",
            )

    def test_export_is_sanitized_and_feature_diverse(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-portfolio-", dir=REPO_ROOT) as temporary:
            path = Path(temporary) / "demo.json"
            payload = export(path)
            raw = path.read_text(encoding="utf-8")
        self.assertEqual(6, len(payload["cases"]))
        self.assertNotIn("@", raw)
        self.assertTrue(any(case["needs_human_approval"] for case in payload["cases"]))

    def test_release_mode_falls_back_to_sanitized_demo(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-portfolio-", dir=REPO_ROOT) as temporary:
            root = Path(temporary)
            demo_dir = root / "portfolio-site" / "dist" / "data"
            demo_dir.mkdir(parents=True)
            export(demo_dir / "demo.json")
            store = ArtifactStore(root)
        self.assertEqual("sanitized_demo", store.mode)
        self.assertEqual(6, store.summary()["case_count"])
        self.assertEqual(6, store.summary()["trace_count"])
        self.assertTrue(store.list_cases(limit=10)["items"])


if __name__ == "__main__":
    unittest.main()
