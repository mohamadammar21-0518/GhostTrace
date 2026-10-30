from __future__ import annotations

import re
import time

from .base import Attempt, LLMClient, LLMError, Message, Usage


class GeminiClient(LLMClient):
    provider = "gemini"
    supports_vision = True

    def __init__(self, api_key: str, model: str, temperature: float, timeout: float, max_retries: int, on_usage=None, on_attempt=None):
        super().__init__(on_usage, on_attempt)
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise LLMError("google-genai is not installed") from exc
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self._types = types
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=max(1, int(timeout * 1000))),
        )

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        """Keep actionable provider details without allowing credentials into logs."""
        message = str(exc)
        message = re.sub(r"AIza[A-Za-z0-9_-]+", "[REDACTED]", message)
        message = re.sub(r"(?i)([?&]key=)[^&\s'\"]+", r"\1[REDACTED]", message)
        message = " ".join(message.split())
        return message[:500] or type(exc).__name__

    def _generate(self, contents, system_instruction: str) -> str:
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=self._types.GenerateContentConfig(
                        system_instruction=system_instruction or None,
                        temperature=self.temperature,
                        response_mime_type="application/json",
                    ),
                )
                text = response.text or ""
                if not text.strip():
                    self._record_attempt(Attempt(self.provider, self.model, attempt + 1, "EMPTY_RESPONSE", "empty_response"))
                    raise LLMError("Gemini returned an empty response")
                metadata = getattr(response, "usage_metadata", None)
                self._record(
                    Usage(
                        self.provider,
                        self.model,
                        int(getattr(metadata, "prompt_token_count", 0) or 0),
                        int(getattr(metadata, "candidates_token_count", 0) or 0),
                    )
                )
                self._record_attempt(Attempt(self.provider, self.model, attempt + 1, "SUCCESS"))
                return text
            except LLMError:
                raise
            except Exception as exc:
                message = self._safe_error(exc)
                auth = any(token in message.casefold() for token in ("401", "403", "unauthorized", "forbidden", "api key"))
                transient = any(token in message.casefold() for token in ("429", "500", "502", "503", "504", "timeout", "temporar"))
                category = "authentication" if auth else ("transient" if transient else "provider_error")
                delay = min(2 ** attempt, 4) if transient and attempt < self.max_retries else 0
                self._record_attempt(
                    Attempt(self.provider, self.model, attempt + 1, "ERROR", category, int(delay * 1000))
                )
                if transient and attempt < self.max_retries:
                    time.sleep(delay)
                    continue
                raise LLMError(f"Gemini request failed: {message}", auth_failure=auth) from exc
        raise LLMError("Gemini request failed")

    @staticmethod
    def _split(messages: list[Message]) -> tuple[str, str]:
        system = "\n".join(message.content for message in messages if message.role == "system")
        user = "\n".join(message.content for message in messages if message.role != "system")
        return system, user

    def complete(self, messages: list[Message]) -> str:
        system, user = self._split(messages)
        return self._generate(user, system)

    def complete_with_image(self, messages: list[Message], image_bytes: bytes, mime_type: str) -> str:
        system, user = self._split(messages)
        contents = [user, self._types.Part.from_bytes(data=image_bytes, mime_type=mime_type)]
        return self._generate(contents, system)
