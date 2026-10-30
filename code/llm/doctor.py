from __future__ import annotations

import json
from dataclasses import replace

from config import Settings

from .base import LLMError, Message
from .factory import get_llm_client


def check_gemini(settings: Settings) -> dict:
    """Run a synthetic provider check without sending repository or dataset content."""
    result = {
        "provider": settings.llm_provider,
        "model": settings.gemini_model,
        "audit_llm_enabled": settings.llm_enabled,
        "key_present": bool(settings.gemini_api_key),
        "status": "FAILED",
    }
    if settings.llm_provider != "gemini":
        result["error"] = "LLM_PROVIDER must be gemini"
        return result
    if not settings.gemini_api_key:
        result["error"] = "GEMINI_API_KEY is missing"
        return result
    # Invoking this command explicitly authorizes one synthetic connectivity call.
    # It must not silently enable Gemini for audit or evaluation commands.
    client = get_llm_client(replace(settings, llm_enabled=True))
    if client is None:
        result["error"] = "Gemini client could not be initialized"
        return result
    try:
        raw = client.complete([
            Message("system", "Return only JSON with exactly one boolean field named ok."),
            Message("user", "This is a synthetic connectivity test. Set ok to true."),
        ])
        if json.loads(raw) != {"ok": True}:
            result["error"] = "Gemini response did not match the expected JSON schema"
            return result
    except (LLMError, json.JSONDecodeError) as exc:
        result["error"] = str(exc)
        return result
    result["status"] = "OK"
    return result
