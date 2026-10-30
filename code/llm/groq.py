from __future__ import annotations

import time

from .base import Attempt, LLMClient, LLMError, Message, Usage


class GroqClient(LLMClient):
    provider = "groq"
    supports_vision = False

    def __init__(self, api_key: str, model: str, temperature: float, timeout: float, max_retries: int, on_usage=None, on_attempt=None):
        super().__init__(on_usage, on_attempt)
        try:
            from groq import Groq
        except ImportError as exc:
            raise LLMError("groq is not installed") from exc
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.max_retries = max_retries
        self._client = Groq(api_key=api_key, timeout=timeout)

    def complete(self, messages: list[Message]) -> str:
        for attempt in range(self.max_retries + 1):
            try:
                response = self._client.chat.completions.create(
                    model=self.model,
                    messages=[{"role": item.role, "content": item.content} for item in messages],
                    temperature=self.temperature,
                    response_format={"type": "json_object"},
                )
                text = response.choices[0].message.content or ""
                if not text.strip():
                    self._record_attempt(Attempt(self.provider, self.model, attempt + 1, "EMPTY_RESPONSE", "empty_response"))
                    raise LLMError("Groq returned an empty response")
                usage = getattr(response, "usage", None)
                self._record(
                    Usage(
                        self.provider,
                        self.model,
                        int(getattr(usage, "prompt_tokens", 0) or 0),
                        int(getattr(usage, "completion_tokens", 0) or 0),
                    )
                )
                self._record_attempt(Attempt(self.provider, self.model, attempt + 1, "SUCCESS"))
                return text
            except LLMError:
                raise
            except Exception as exc:
                message = str(exc)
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
                raise LLMError(f"Groq request failed: {type(exc).__name__}", auth_failure=auth) from exc
        raise LLMError("Groq request failed")
