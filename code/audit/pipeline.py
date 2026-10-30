from __future__ import annotations

from pathlib import Path

from config import Settings
from llm.base import Attempt, LLMClient, Usage
from llm.cache import ResponseCache
from llm.factory import get_llm_client
from observability import CostAccumulator, render_usage_report

from .engine import Augmenters, DeletionAuditEngine, read_csv
from .intent import make_intent_augmenter
from .state import make_state_augmenter
from .vision import make_evidence_augmenter


class AuditPipeline:
    def __init__(
        self,
        settings: Settings,
        cost_accumulator: CostAccumulator | None = None,
        client: LLMClient | None = None,
    ):
        self.settings = settings
        self.cost = cost_accumulator or CostAccumulator(settings.llm_pricing_tier)
        self.llm_disabled = False
        selected_client = client or get_llm_client(
            settings,
            on_usage=self.record_usage,
            on_attempt=self.record_attempt,
        )
        self.client = selected_client
        self.cache = ResponseCache(settings.cache_dir) if settings.cache_dir else None
        self.run_mode = (
            "rule-based (LLM disabled or unavailable)"
            if selected_client is None
            else f"LLM: {selected_client.provider}/{selected_client.model}"
        )
        # The indexed rule engine must exist before the evidence hook captures it.
        self.rule_engine = DeletionAuditEngine(settings.dataset_dir, augmenters=None)
        if selected_client is not None:
            self.rule_engine.augmenters = self._build_augmenters(selected_client)

    def _build_augmenters(self, client: LLMClient) -> Augmenters:
        return Augmenters(
            intent=make_intent_augmenter(client, self, self.cache),
            evidence=make_evidence_augmenter(client, self, self.cache, self.rule_engine.evidence),
            state=make_state_augmenter(client, self, self.cache),
        )

    def record_usage(self, usage: Usage, *, cache_hit: bool = False) -> None:
        self.cost.record(usage, cache_hit=cache_hit)

    def record_attempt(self, attempt: Attempt) -> None:
        self.cost.record_attempt(attempt)

    def record_fallback(self, stage: str, reason: str) -> None:
        self.cost.record_fallback(stage, reason)

    def run(self, request_path: Path, output_path: Path, trace_path: Path | None = None) -> None:
        self.rule_engine.run(request_path, output_path, trace_path=trace_path)
        report = Path(__file__).resolve().parents[1] / "evaluation" / "usage_report.md"
        render_usage_report(self.cost, self.run_mode, report, len(read_csv(request_path)))
