from __future__ import annotations

import logging

from config import Settings

from .base import LLMClient, LLMError


log = logging.getLogger(__name__)


def get_llm_client(settings: Settings, on_usage=None, on_attempt=None) -> LLMClient | None:
    if not settings.llm_enabled:
        log.info("LLM disabled; using deterministic engine")
        return None
    try:
        if settings.llm_provider == "gemini":
            if not settings.gemini_api_key:
                log.warning("GEMINI_API_KEY is missing; using deterministic engine")
                return None
            from .gemini import GeminiClient

            return GeminiClient(
                settings.gemini_api_key, settings.gemini_model, settings.temperature,
                settings.timeout, settings.max_retries, on_usage, on_attempt,
            )
        if not settings.groq_api_key:
            log.warning("GROQ_API_KEY is missing; using deterministic engine")
            return None
        from .groq import GroqClient

        return GroqClient(
            settings.groq_api_key, settings.groq_model, settings.temperature,
            settings.timeout, settings.max_retries, on_usage, on_attempt,
        )
    except (ImportError, LLMError) as exc:
        log.warning("LLM client unavailable; using deterministic engine (%s)", type(exc).__name__)
        return None
