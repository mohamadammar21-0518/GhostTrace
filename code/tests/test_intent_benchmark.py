from __future__ import annotations

import sys
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from evaluation.intent_benchmark import DEFAULT_CASES, deterministic_prediction, load_cases, metric


class IntentBenchmarkTests(unittest.TestCase):
    def test_dataset_is_balanced_multilingual_and_unique(self) -> None:
        cases = load_cases(DEFAULT_CASES)
        self.assertEqual(40, len(cases))
        self.assertEqual(40, len({case["case_id"] for case in cases}))
        self.assertGreaterEqual(len({case["language"] for case in cases}), 7)
        self.assertGreaterEqual(sum(case["expected"] for case in cases), 15)
        self.assertGreaterEqual(sum(not case["expected"] for case in cases), 15)

    def test_metric_calculation(self) -> None:
        cases = [
            {"case_id": "a", "expected": True},
            {"case_id": "b", "expected": False},
        ]
        result = metric(cases, {"a": True, "b": True})
        self.assertEqual(0.5, result["accuracy"])
        self.assertEqual(1, result["fp"])

    def test_deterministic_predictor_matches_production_negative_precedence(self) -> None:
        self.assertFalse(deterministic_prediction("Do not delete my account."))
        self.assertFalse(deterministic_prediction("Delete the phone number and keep everything else."))
        self.assertTrue(deterministic_prediction("Permanently erase my account."))


if __name__ == "__main__":
    unittest.main()
