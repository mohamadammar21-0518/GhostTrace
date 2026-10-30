from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from typing import Callable


@dataclass(frozen=True)
class Message:
    role: str
    content: str


@dataclass(frozen=True)
class Usage:
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0

    def to_dict(self) -> dict[str, str | int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> "Usage":
        return cls(
            provider=str(value.get("provider", "")),
            model=str(value.get("model", "")),
            input_tokens=int(value.get("input_tokens", 0)),
            output_tokens=int(value.get("output_tokens", 0)),
        )


@dataclass(frozen=True)
class Attempt:
    provider: str
    model: str
    attempt_no: int
    outcome: str
    error_category: str = ""
    retry_delay_ms: int = 0


class LLMError(RuntimeError):
    def __init__(self, message: str, *, auth_failure: bool = False):
        super().__init__(message)
        self.auth_failure = auth_failure


class LLMClient(ABC):
    provider: str
    model: str
    supports_vision = False

    def __init__(
        self,
        on_usage: Callable[[Usage], None] | None = None,
        on_attempt: Callable[[Attempt], None] | None = None,
    ):
        self.on_usage = on_usage
        self.on_attempt = on_attempt

    @abstractmethod
    def complete(self, messages: list[Message]) -> str:
        raise NotImplementedError

    def complete_with_image(self, messages: list[Message], image_bytes: bytes, mime_type: str) -> str:
        raise NotImplementedError("This provider does not support image input")

    def _record(self, usage: Usage) -> None:
        if self.on_usage:
            self.on_usage(usage)

    def _record_attempt(self, attempt: Attempt) -> None:
        if self.on_attempt:
            self.on_attempt(attempt)
