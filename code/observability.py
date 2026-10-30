from __future__ import annotations

import logging
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from llm.base import Attempt, Usage


def configure_logging(level: str) -> None:
    logging.basicConfig(level=getattr(logging, level, logging.INFO), format="level=%(levelname)s logger=%(name)s message=%(message)s")


@dataclass
class CostAccumulator:
    pricing_tier: str = "free"
    usages: list[Usage] = field(default_factory=list)
    cache_hits: int = 0
    network_calls: int = 0
    attempts: list[Attempt] = field(default_factory=list)
    fallbacks: Counter[str] = field(default_factory=Counter)

    def record(self, usage: Usage, *, cache_hit: bool = False) -> None:
        self.usages.append(usage)
        if cache_hit:
            self.cache_hits += 1
        else:
            self.network_calls += 1

    def record_attempt(self, attempt: Attempt) -> None:
        self.attempts.append(attempt)

    def record_fallback(self, stage: str, reason: str) -> None:
        self.fallbacks[f"{stage}:{reason}"] += 1

    def totals(self) -> dict[tuple[str, str], dict[str, int]]:
        totals: dict[tuple[str, str], dict[str, int]] = defaultdict(
            lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        )
        for usage in self.usages:
            item = totals[(usage.provider, usage.model)]
            item["calls"] += 1
            item["input_tokens"] += usage.input_tokens
            item["output_tokens"] += usage.output_tokens
        return dict(totals)


def render_usage_report(cost: CostAccumulator, run_mode: str, path: Path, request_count: int) -> None:
    totals = cost.totals()
    total_calls = sum(item["calls"] for item in totals.values())
    input_tokens = sum(item["input_tokens"] for item in totals.values())
    output_tokens = sum(item["output_tokens"] for item in totals.values())
    total_tokens = input_tokens + output_tokens
    attempt_totals = Counter((item.provider, item.model) for item in cost.attempts)
    failed_totals = Counter(
        (item.provider, item.model) for item in cost.attempts if item.outcome != "SUCCESS"
    )
    retry_totals = Counter(
        (item.provider, item.model) for item in cost.attempts if item.attempt_no > 1
    )
    rows = []
    for provider, model in sorted(set(totals) | set(attempt_totals)):
        item = totals.get((provider, model), {"calls": 0, "input_tokens": 0, "output_tokens": 0})
        rows.append(
            f"| {provider} | {model} | {item['calls']} | {attempt_totals[(provider, model)]} | "
            f"{retry_totals[(provider, model)]} | {failed_totals[(provider, model)]} | {item['input_tokens']} | "
            f"{item['output_tokens']} | $0.00* |"
        )
    if not rows:
        rows.append("| None | None | 0 | 0 | 0 | 0 | 0 | 0 | $0.00 |")
    fallback_rows = "\n".join(
        f"| {name} | {count} |" for name, count in sorted(cost.fallbacks.items())
    ) or "| None | 0 |"
    average = total_tokens / request_count if request_count else 0
    text = (
        "# Usage Report\n\n## Final run\n\n"
        f"- Run mode: {run_mode}\n"
        f"- Pricing-tier assumption: {cost.pricing_tier}\n\n"
        "| Provider | Model | Logical results | Provider attempts | Retry attempts | Failed attempts | Input tokens | Output tokens | Estimated cost |\n"
        "|---|---|---:|---:|---:|---:|---:|---:|---:|\n"
        + "\n".join(rows)
        + "\n\n"
        f"- Logical model results: {total_calls}\n"
        f"- Successful uncached provider responses: {cost.network_calls}\n"
        f"- Provider attempts including retries: {len(cost.attempts)}\n"
        f"- Failed provider attempts: {sum(item.outcome != 'SUCCESS' for item in cost.attempts)}\n"
        f"- Cache hits replayed: {cost.cache_hits}\n"
        f"- Total input tokens: {input_tokens}\n"
        f"- Total output tokens: {output_tokens}\n"
        f"- Total tokens: {total_tokens}\n"
        f"- Average tokens per request: {average:.2f}\n"
        "- Estimated total cost: $0.00*\n"
        "- Estimated cost per request: $0.00*\n\n"
        "## Deterministic fallback telemetry\n\n"
        "| Stage and reason | Count |\n|---|---:|\n"
        + fallback_rows
        + "\n\n"
        "* `$0.00` is valid only for the configured free-tier assumption. The program never enables an LLM unless `LLM_ENABLED=true`; use a key attached only to a free-tier project when strict zero cost is required.\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
