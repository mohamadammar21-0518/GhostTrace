from __future__ import annotations

import json

from llm.base import LLMClient, Message
from llm.cache import ResponseCache

from .engine import Observation, Subject
from .llm_stage import llm_propose_and_validate


def make_state_augmenter(client: LLMClient, pipeline, cache: ResponseCache | None):
    def disambiguate(
        request: dict[str, str],
        subject: Subject,
        observations: list[Observation],
        candidate_events: list[dict],
        fallback_id: str,
    ) -> str | None:
        candidate_ids = {item["resource_id"] for item in candidate_events}
        context = {
            "case": {
                key: request.get(key, "")
                for key in ("requested_at", "reported_status", "reported_at", "audit_at")
            },
            "subject_user_id": subject.user_id,
            "observed_resources": [
                {
                    "system_id": item.system_id,
                    "resource_id": item.resource_id,
                    "state": item.state,
                    "observed_at": item.observed_at.isoformat(),
                }
                for item in observations
            ],
            "candidate_events": candidate_events,
            "fallback_resource_id": fallback_id,
        }
        messages = [
            Message(
                "system",
                "Choose the account resource most strongly linked to the supplied deletion workflow. "
                "Use only a candidate resource_id. If evidence is insufficient, return null. "
                "Return JSON: {\"chosen_resource_id\": string|null, \"reason\": string}.",
            ),
            Message("user", json.dumps(context, ensure_ascii=False, sort_keys=True)),
        ]

        def valid(value) -> bool:
            return (
                isinstance(value, dict)
                and (value.get("chosen_resource_id") is None or value.get("chosen_resource_id") in candidate_ids)
                and isinstance(value.get("reason", ""), str)
            )

        result = llm_propose_and_validate(
            client,
            pipeline,
            cache,
            messages,
            valid,
            lambda: {"chosen_resource_id": fallback_id, "reason": "deterministic fallback"},
            stage="state_disambiguation",
        )
        return result.get("chosen_resource_id") or fallback_id

    return disambiguate
