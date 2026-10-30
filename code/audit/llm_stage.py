from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Callable
from typing import Any

from llm.base import Attempt, LLMClient, LLMError, Message, Usage
from llm.cache import ResponseCache


log = logging.getLogger(__name__)


def cache_key(client: LLMClient, messages: list[Message], vision: tuple[bytes, str] | None = None) -> str:
    payload = {
        "provider": client.provider,
        "model": client.model,
        "messages": [{"role": item.role, "content": item.content} for item in messages],
        "image_sha256": hashlib.sha256(vision[0]).hexdigest() if vision else "",
        "mime_type": vision[1] if vision else "",
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def try_parse_json(raw: str) -> Any | None:
    candidate = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", candidate, re.DOTALL | re.IGNORECASE)
    if fenced:
        candidate = fenced.group(1)
    try:
        return json.loads(candidate)
    except (json.JSONDecodeError, TypeError):
        return None


def llm_propose_and_validate(
    client: LLMClient | None,
    pipeline,
    cache: ResponseCache | None,
    messages: list[Message],
    schema_validator: Callable[[Any], bool],
    fallback_fn: Callable[[], Any],
    *,
    vision: tuple[bytes, str] | None = None,
    stage: str = "unspecified",
):
    def fallback(reason: str):
        if hasattr(pipeline, "record_fallback"):
            pipeline.record_fallback(stage, reason)
        return fallback_fn()

    if client is None or pipeline.llm_disabled:
        return fallback("client_unavailable" if client is None else "run_disabled")
    if vision is not None and not getattr(client, "supports_vision", False):
        return fallback("vision_unsupported")
    key = cache_key(client, messages, vision)
    cached = cache.get(key) if cache else None
    if cached is not None:
        raw, usage = cached
        if usage:
            pipeline.record_usage(usage, cache_hit=True)
    else:
        captured: dict[str, Usage] = {}
        attempts: list[Attempt] = []
        original_callback = client.on_usage
        original_attempt_callback = client.on_attempt
        client.on_usage = lambda usage: captured.__setitem__("usage", usage)
        client.on_attempt = attempts.append
        try:
            raw = (
                client.complete(messages)
                if vision is None
                else client.complete_with_image(messages, vision[0], vision[1])
            )
        except LLMError as exc:
            if exc.auth_failure:
                pipeline.llm_disabled = True
                log.warning("LLM authentication failed; disabling LLM for this run: %s", exc)
            else:
                log.warning("LLM call failed; using deterministic fallback: %s", exc)
            return fallback("authentication" if exc.auth_failure else "provider_error")
        except Exception as exc:
            log.warning("Unexpected LLM failure; using deterministic fallback (%s)", type(exc).__name__)
            return fallback("unexpected_error")
        finally:
            client.on_usage = original_callback
            client.on_attempt = original_attempt_callback
            for attempt in attempts:
                pipeline.record_attempt(attempt)
        usage = captured.get("usage")
        if usage:
            pipeline.record_usage(usage, cache_hit=False)
        if cache:
            try:
                cache.put(key, raw, usage)
            except OSError:
                log.warning("Could not write LLM cache; continuing without cache")
    parsed = try_parse_json(raw)
    if parsed is None or not schema_validator(parsed):
        log.warning("LLM response failed schema validation; using deterministic fallback")
        return fallback("invalid_json" if parsed is None else "schema_rejected")
    return parsed
