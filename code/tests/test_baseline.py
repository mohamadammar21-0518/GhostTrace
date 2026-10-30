from __future__ import annotations

import sys
import json
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from deletion_audit import (
    DeletionAuditEngine,
    EvidenceIndex,
    IdentityIndex,
    Observation,
    Subject,
    read_csv,
)
from audit.intent import make_intent_augmenter
from audit.llm_stage import cache_key, llm_propose_and_validate
from audit.pipeline import AuditPipeline
from audit.vision import make_evidence_augmenter
from config import Settings
from llm.base import Attempt, LLMClient, LLMError, Message, Usage
from llm.cache import ResponseCache
from llm.factory import get_llm_client
from llm.doctor import check_gemini
from observability import CostAccumulator, render_usage_report


class FakeLLMClient(LLMClient):
    provider = "fake"

    def __init__(self, response: str, *, supports_vision: bool = False, error: Exception | None = None):
        super().__init__()
        self.model = "fake-model"
        self.response = response
        self.supports_vision = supports_vision
        self.error = error
        self.calls = 0

    def complete(self, messages: list[Message]) -> str:
        self.calls += 1
        if self.error:
            raise self.error
        self._record(Usage(self.provider, self.model, 10, 4))
        return self.response

    def complete_with_image(self, messages: list[Message], image_bytes: bytes, mime_type: str) -> str:
        return self.complete(messages)


class DummyPipeline:
    def __init__(self):
        self.llm_disabled = False
        self.usages: list[tuple[Usage, bool]] = []

    def record_usage(self, usage: Usage, *, cache_hit: bool = False) -> None:
        self.usages.append((usage, cache_hit))


class BaselineTests(unittest.TestCase):
    def test_gemini_check_uses_only_synthetic_prompt(self) -> None:
        client = FakeLLMClient('{"ok": true}')
        settings = Settings(llm_enabled=True, gemini_api_key="synthetic-key")
        with patch("llm.doctor.get_llm_client", return_value=client):
            result = check_gemini(settings)
        self.assertEqual("OK", result["status"])
        self.assertEqual(1, client.calls)
        self.assertNotIn("synthetic-key", json.dumps(result))

    def test_gemini_check_reports_missing_key_without_call(self) -> None:
        result = check_gemini(Settings(llm_enabled=False, gemini_api_key=""))
        self.assertEqual("FAILED", result["status"])
        self.assertIn("GEMINI_API_KEY", result["error"])

    def test_gemini_check_does_not_require_audit_feature_flag(self) -> None:
        client = FakeLLMClient('{"ok": true}')
        settings = Settings(llm_enabled=False, gemini_api_key="synthetic-key")
        with patch("llm.doctor.get_llm_client", return_value=client) as factory:
            result = check_gemini(settings)
        self.assertEqual("OK", result["status"])
        self.assertFalse(result["audit_llm_enabled"])
        self.assertTrue(factory.call_args.args[0].llm_enabled)

    def test_historical_email_only_identity_resolves(self) -> None:
        identities = IdentityIndex(REPO_ROOT / "dataset")
        current_emails = {
            row["email"].strip().casefold()
            for row in read_csv(REPO_ROOT / "dataset" / "user_identities.csv")
        }
        historical = next(
            row
            for row in read_csv(REPO_ROOT / "dataset" / "user_audit_log.csv")
            if row["field_name"] == "email"
            and row["old_value"].strip().casefold() not in current_emails
        )
        self.assertEqual(
            historical["user_id"],
            identities.resolve(historical["old_value"]).user_id,
        )

    def test_every_evaluation_email_resolves(self) -> None:
        identities = IdentityIndex(REPO_ROOT / "dataset")
        requests = read_csv(REPO_ROOT / "dataset" / "deletion_requests.csv")
        self.assertEqual(518, len(requests))
        for request in requests:
            self.assertTrue(identities.resolve(request["email"]).user_id)

    def test_non_deletion_override(self) -> None:
        engine = object.__new__(DeletionAuditEngine)
        self.assertFalse(engine._authorizes_deletion("Please keep my account and only stop promotional emails."))
        self.assertTrue(engine._authorizes_deletion("このアカウントを完全に削除してください。"))

    def test_latest_observation_wins(self) -> None:
        older = Observation(
            "evidence_01", datetime(2026, 1, 1, tzinfo=timezone.utc), "account_service",
            "account_1", "USER_PROFILE", "PRESENT", "email=a@example.test",
        )
        newer = Observation(
            "evidence_02", datetime(2026, 1, 2, tzinfo=timezone.utc), "account_service",
            "account_1", "USER_PROFILE", "ABSENT", "lookup=a@example.test rows=0",
        )
        self.assertEqual([newer], EvidenceIndex._latest([older, newer]))

    def test_evidence_after_audit_at_cannot_change_state(self) -> None:
        cutoff = datetime(2026, 1, 2, tzinfo=timezone.utc)
        before = Observation(
            "evidence_before", datetime(2026, 1, 1, tzinfo=timezone.utc),
            "account_service", "account_1", "USER_PROFILE", "PRESENT",
            "resource_id=account_1 email=person@example.test",
        )
        after = Observation(
            "evidence_after", datetime(2026, 1, 3, tzinfo=timezone.utc),
            "account_service", "account_1", "USER_PROFILE", "ABSENT",
            "resource_id=account_1 email=person@example.test rows=0",
        )
        evidence = object.__new__(EvidenceIndex)
        evidence.observations = [before, after]
        evidence.owner_hints = {}
        evidence.related_resources = {}
        subject = Subject(
            "user_1", frozenset(), frozenset({"person@example.test"}),
            frozenset(), frozenset(),
        )
        self.assertEqual([before], evidence.for_subject(subject, cutoff))

    def test_planner_orders_process_before_records(self) -> None:
        engine = object.__new__(DeletionAuditEngine)
        when = datetime(2026, 1, 1, tzinfo=timezone.utc)
        observations = [
            Observation("evidence_01", when, "search_service", "search_2", "SEARCH_INDEX_ENTRY", "PRESENT", ""),
            Observation("evidence_01", when, "integration_service", "data_flow_2", "DATA_FLOW", "ACTIVE", ""),
        ]
        steps = engine._plan(observations)
        self.assertEqual([1, 2, 3, 4, 5, 6], [step["step_no"] for step in steps])
        self.assertEqual("REPORT_REMAINING_RECORD", steps[0]["operation"])
        self.assertEqual("REPORT_ACTIVE_DATA_FLOW", steps[1]["operation"])
        self.assertEqual("DISABLE_DATA_FLOW", steps[2]["operation"])
        self.assertEqual("DELETE_RECORD", steps[3]["operation"])

    def test_wrapper_sql_uses_row_origin_and_collection(self) -> None:
        evidence = EvidenceIndex(REPO_ROOT / "dataset")
        matches = [item for item in evidence.observations if item.resource_id == "audit_record_9528"]
        self.assertTrue(matches)
        self.assertTrue(all(item.system_id == "security_service" for item in matches))
        self.assertTrue(all(item.category == "SECURITY_AUDIT_LOG" for item in matches))

    def test_empty_json_snapshot_can_prove_account_absence(self) -> None:
        evidence = EvidenceIndex(REPO_ROOT / "dataset")
        observation = evidence.absence_observation(
            "account_service",
            "account_4857",
            datetime(2026, 9, 15, 12, 0, tzinfo=timezone.utc),
        )
        self.assertIsNotNone(observation)
        self.assertEqual("evidence_51", observation.evidence_id)
        self.assertEqual("ABSENT", observation.state)

    def test_identifiable_support_message_is_not_treated_as_redacted(self) -> None:
        state = EvidenceIndex._infer_state(
            "support_1 | SUPPORT_MESSAGE | IDENTIFIABLE | customer@example.test",
            "support_1",
            "text",
        )
        self.assertEqual("PRESENT", state)

    def test_retained_tombstone_with_prohibited_pii_is_redacted_not_deleted(self) -> None:
        engine = object.__new__(DeletionAuditEngine)
        raw = (
            "resource_id=tombstone_1 subject_reference=user_1 "
            "email=person@example.test phone=+1-555-0100"
        )
        state = EvidenceIndex._infer_state(raw, "tombstone_1", "ACCOUNT_TOMBSTONE")
        observation = Observation(
            "evidence_01", datetime(2026, 1, 1, tzinfo=timezone.utc),
            "identity_service", "tombstone_1", "ACCOUNT_TOMBSTONE", state, raw,
        )
        steps = engine._plan([observation])
        self.assertEqual("PRESENT", state)
        self.assertEqual("REPORT_EXPOSED_PII", steps[0]["operation"])
        self.assertEqual("REDACT_RECORD", steps[1]["operation"])
        self.assertNotIn("DELETE_RECORD", {step["operation"] for step in steps})


class LLMAugmentationTests(unittest.TestCase):
    def test_fake_client_complete_returns_text(self) -> None:
        client = FakeLLMClient('{"ok":true}')
        usages: list[Usage] = []
        client.on_usage = usages.append
        self.assertEqual('{"ok":true}', client.complete([Message("user", "test")]))
        self.assertEqual(1, len(usages))

    def test_cache_hit_is_deterministic_and_replays_usage(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-cache-", dir=REPO_ROOT) as temporary:
            cache = ResponseCache(Path(temporary))
            usage = Usage("fake", "fake-model", 3, 2)
            cache.put("key", '{"ok":true}', usage)
            self.assertEqual(('{"ok":true}', usage), cache.get("key"))

    def test_cache_key_depends_on_provider_model_prompt_and_image(self) -> None:
        client = FakeLLMClient("{}")
        first = cache_key(client, [Message("user", "a")])
        second = cache_key(client, [Message("user", "b")])
        third = cache_key(client, [Message("user", "a")], (b"image", "image/png"))
        self.assertEqual(3, len({first, second, third}))

    def test_llm_propose_validates_and_uses_llm(self) -> None:
        client = FakeLLMClient('{"ok":true}')
        pipeline = DummyPipeline()
        result = llm_propose_and_validate(
            client, pipeline, None, [Message("user", "x")],
            lambda value: value == {"ok": True}, lambda: {"ok": False},
        )
        self.assertEqual({"ok": True}, result)
        self.assertEqual(1, client.calls)

    def test_llm_propose_falls_back_on_invalid_json(self) -> None:
        result = llm_propose_and_validate(
            FakeLLMClient("not json"), DummyPipeline(), None, [Message("user", "x")],
            lambda value: True, lambda: "fallback",
        )
        self.assertEqual("fallback", result)

    def test_llm_propose_falls_back_on_schema_failure(self) -> None:
        result = llm_propose_and_validate(
            FakeLLMClient('{"wrong":true}'), DummyPipeline(), None, [Message("user", "x")],
            lambda value: "ok" in value, lambda: "fallback",
        )
        self.assertEqual("fallback", result)

    def test_llm_propose_falls_back_when_client_none(self) -> None:
        self.assertEqual(
            "fallback",
            llm_propose_and_validate(
                None, DummyPipeline(), None, [], lambda value: True, lambda: "fallback"
            ),
        )

    def test_llm_auth_failure_disables_for_run(self) -> None:
        client = FakeLLMClient("", error=LLMError("bad auth", auth_failure=True))
        pipeline = DummyPipeline()
        for _ in range(2):
            self.assertEqual(
                "fallback",
                llm_propose_and_validate(
                    client, pipeline, None, [], lambda value: True, lambda: "fallback"
                ),
            )
        self.assertTrue(pipeline.llm_disabled)
        self.assertEqual(1, client.calls)

    def test_llm_failure_log_includes_safe_diagnostic(self) -> None:
        client = FakeLLMClient("", error=LLMError("Gemini request failed: 429 RESOURCE_EXHAUSTED"))
        with self.assertLogs("audit.llm_stage", level="WARNING") as captured:
            result = llm_propose_and_validate(
                client, DummyPipeline(), None, [], lambda value: True, lambda: "fallback"
            )
        self.assertEqual("fallback", result)
        self.assertIn("429 RESOURCE_EXHAUSTED", captured.output[0])

    def test_vision_skipped_for_text_only_provider(self) -> None:
        client = FakeLLMClient('{}', supports_vision=False)
        result = llm_propose_and_validate(
            client, DummyPipeline(), None, [], lambda value: True, lambda: "fallback",
            vision=(b"image", "image/png"),
        )
        self.assertEqual("fallback", result)
        self.assertEqual(0, client.calls)

    def test_intent_hard_phrase_overrides_llm(self) -> None:
        client = FakeLLMClient('{"authorizes_deletion":true}')
        augmenter = make_intent_augmenter(client, DummyPipeline(), None)
        self.assertFalse(augmenter("Please keep my account.", True))
        self.assertEqual(0, client.calls)

    def test_explicit_deletion_cannot_be_vetoed_by_llm(self) -> None:
        client = FakeLLMClient('{"authorizes_deletion":false}')
        augmenter = make_intent_augmenter(client, DummyPipeline(), None)
        self.assertTrue(augmenter("Please close my account permanently.", True))
        self.assertEqual(0, client.calls)

    def test_ambiguous_intent_uses_llm(self) -> None:
        client = FakeLLMClient('{"authorizes_deletion":true}')
        augmenter = make_intent_augmenter(client, DummyPipeline(), None)
        self.assertTrue(augmenter("Please scrub my digital presence.", True))
        self.assertEqual(1, client.calls)

    def test_intent_llm_multilingual_accepted(self) -> None:
        augmenter = make_intent_augmenter(
            FakeLLMClient('{"authorizes_deletion":true}'), DummyPipeline(), None
        )
        self.assertTrue(augmenter("このアカウントを完全に削除してください。", True))

    def test_config_defaults_and_redaction(self) -> None:
        settings = Settings(gemini_api_key="secret", groq_api_key="other")
        rendered = repr(settings)
        self.assertFalse(settings.llm_enabled)
        self.assertNotIn("secret", rendered)
        self.assertNotIn("other", rendered)

    def test_config_no_key_disables_llm(self) -> None:
        self.assertIsNone(get_llm_client(Settings(llm_enabled=True)))

    def test_key_without_explicit_opt_in_stays_offline(self) -> None:
        self.assertIsNone(get_llm_client(Settings(llm_enabled=False, gemini_api_key="unused")))

    def test_cost_accumulator_aggregates(self) -> None:
        cost = CostAccumulator()
        cost.record(Usage("fake", "model", 3, 2))
        cost.record(Usage("fake", "model", 4, 1), cache_hit=True)
        cost.record_attempt(Attempt("fake", "model", 1, "SUCCESS"))
        cost.record_attempt(Attempt("fake", "model", 2, "ERROR", "transient", 1000))
        self.assertEqual(
            {"calls": 2, "input_tokens": 7, "output_tokens": 3},
            cost.totals()[("fake", "model")],
        )
        self.assertEqual(1, cost.network_calls)
        self.assertEqual(1, cost.cache_hits)
        self.assertEqual(2, len(cost.attempts))

    def test_usage_report_includes_failed_attempt_without_usage(self) -> None:
        cost = CostAccumulator()
        cost.record_attempt(Attempt("gemini", "test-model", 1, "ERROR", "transient", 1000))
        with tempfile.TemporaryDirectory(prefix=".test-usage-", dir=REPO_ROOT) as temporary:
            report = Path(temporary) / "usage.md"
            render_usage_report(cost, "test", report, 1)
            text = report.read_text(encoding="utf-8")
        self.assertIn("| gemini | test-model | 0 | 1 | 0 | 1 |", text)

    def test_usage_report_counts_retry_and_fallback_reasons(self) -> None:
        cost = CostAccumulator()
        cost.record_attempt(Attempt("gemini", "test-model", 1, "ERROR", "transient", 1000))
        cost.record_attempt(Attempt("gemini", "test-model", 2, "SUCCESS"))
        cost.record_fallback("intent", "schema_rejected")
        with tempfile.TemporaryDirectory(prefix=".test-usage-", dir=REPO_ROOT) as temporary:
            report = Path(temporary) / "usage.md"
            render_usage_report(cost, "test", report, 1)
            text = report.read_text(encoding="utf-8")
        self.assertIn("| gemini | test-model | 0 | 2 | 1 | 1 |", text)
        self.assertIn("| intent:schema_rejected | 1 |", text)

    def test_pipeline_no_key_matches_rule_engine(self) -> None:
        settings = Settings(dataset_dir=REPO_ROOT / "dataset", cache_dir=None)
        pipeline = AuditPipeline(settings)
        standalone = DeletionAuditEngine(REPO_ROOT / "dataset")
        for request in read_csv(REPO_ROOT / "dataset" / "sample_deletion_requests.csv")[:3]:
            self.assertEqual(standalone.audit(request), pipeline.rule_engine.audit(request))

    def test_enabled_pipeline_builds_hooks_after_engine(self) -> None:
        with tempfile.TemporaryDirectory(prefix=".test-pipeline-", dir=REPO_ROOT) as temporary:
            dataset = Path(temporary)
            (dataset / "evidence_files.csv").write_text(
                "file_id,file_path,origin,captured_at\n", encoding="utf-8"
            )

            class FakeEngine:
                def __init__(self, dataset_dir, augmenters=None):
                    self.augmenters = augmenters
                    self.evidence = SimpleNamespace(dataset_dir=dataset_dir, observations=[])

            settings = Settings(llm_enabled=True, dataset_dir=dataset, cache_dir=None)
            with patch("audit.pipeline.DeletionAuditEngine", FakeEngine):
                pipeline = AuditPipeline(settings, client=FakeLLMClient('{}'))
            self.assertIsNotNone(pipeline.rule_engine.augmenters)
            self.assertTrue(callable(pipeline.rule_engine.augmenters.evidence))

    def _vision_result(self) -> list[Observation]:
        with tempfile.TemporaryDirectory(prefix=".test-vision-", dir=REPO_ROOT) as temporary:
            dataset = Path(temporary)
            (dataset / "evidence").mkdir()
            (dataset / "evidence" / "screen.png").write_bytes(b"fake-png")
            (dataset / "evidence_files.csv").write_text(
                "file_id,file_path,origin,captured_at\n"
                "evidence_test,evidence/screen.png,account_admin_portal,2026-01-02T00:00:00Z\n",
                encoding="utf-8",
            )
            evidence = object.__new__(EvidenceIndex)
            evidence.dataset_dir = dataset
            evidence.observations = [
                Observation(
                    "evidence_test", datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "account_service", "account_1", "USER_PROFILE", "PRESENT",
                    "account_1 person@example.test",
                )
            ]
            response = json.dumps(
                {"items": [{"resource_id": "account_1", "identifiers": ["person@example.test"], "notes": "account_1 is present"}]}
            )
            augmenter = make_evidence_augmenter(
                FakeLLMClient(response, supports_vision=True), DummyPipeline(), None, evidence
            )
            subject = Subject(
                "user_1", frozenset(), frozenset({"person@example.test"}), frozenset(), frozenset()
            )
            return augmenter(
                subject,
                list(evidence.observations),
                datetime(2026, 1, 3, tzinfo=timezone.utc),
                datetime(2025, 12, 31, tzinfo=timezone.utc),
            )

    def test_vision_envelope_items_are_consumed(self) -> None:
        result = self._vision_result()
        self.assertEqual("account_1 is present", result[0].raw)

    def test_vision_observations_use_latest_deduplication(self) -> None:
        result = self._vision_result()
        self.assertEqual(1, len(result))
        self.assertEqual(datetime(2026, 1, 2, tzinfo=timezone.utc), result[0].observed_at)


if __name__ == "__main__":
    unittest.main()
