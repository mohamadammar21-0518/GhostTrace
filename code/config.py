from __future__ import annotations

import os
from dataclasses import dataclass, fields
from functools import lru_cache
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # The deterministic path must remain runnable without optional packages.
    load_dotenv = None


REPO_ROOT = Path(__file__).resolve().parents[1]
if load_dotenv:
    load_dotenv(REPO_ROOT / ".env", override=False)


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().casefold() in {"1", "true", "yes", "on"}


@dataclass(frozen=True, repr=False)
class Settings:
    llm_enabled: bool = False
    llm_provider: str = "gemini"
    gemini_api_key: str = ""
    groq_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    groq_model: str = "qwen/qwen3.8-27b"
    llm_pricing_tier: str = "free"
    temperature: float = 0.0
    cache_dir: Path | None = REPO_ROOT / ".llm_cache"
    timeout: float = 60.0
    max_retries: int = 2
    dataset_dir: Path = REPO_ROOT / "dataset"
    requests_path: Path = REPO_ROOT / "dataset" / "deletion_requests.csv"
    output_path: Path = REPO_ROOT / "output.csv"
    log_level: str = "INFO"
    enable_text_cache: bool = True

    def __repr__(self) -> str:
        values = []
        for field in fields(self):
            value = "<redacted>" if field.name.endswith("api_key") else getattr(self, field.name)
            values.append(f"{field.name}={value!r}")
        return f"Settings({', '.join(values)})"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    provider = os.getenv("LLM_PROVIDER", "gemini").strip().casefold()
    if provider not in {"gemini", "groq"}:
        raise ValueError("LLM_PROVIDER must be 'gemini' or 'groq'")
    pricing_tier = os.getenv("LLM_PRICING_TIER", "free").strip().casefold()
    if pricing_tier not in {"free", "paid"}:
        raise ValueError("LLM_PRICING_TIER must be 'free' or 'paid'")
    temperature = float(os.getenv("LLM_TEMPERATURE", "0"))
    if temperature != 0:
        raise ValueError("LLM_TEMPERATURE is locked to 0 for deterministic runs")
    cache_value = os.getenv("LLM_CACHE_DIR", str(REPO_ROOT / ".llm_cache")).strip()
    return Settings(
        llm_enabled=_bool("LLM_ENABLED", False),
        llm_provider=provider,
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.getenv("GROQ_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        groq_model=os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b"),
        llm_pricing_tier=pricing_tier,
        temperature=temperature,
        cache_dir=Path(cache_value) if cache_value else None,
        timeout=float(os.getenv("LLM_TIMEOUT", "60")),
        max_retries=int(os.getenv("LLM_MAX_RETRIES", "2")),
        dataset_dir=Path(os.getenv("DATASET_DIR", str(REPO_ROOT / "dataset"))),
        requests_path=Path(os.getenv("REQUESTS_PATH", str(REPO_ROOT / "dataset" / "deletion_requests.csv"))),
        output_path=Path(os.getenv("OUTPUT_PATH", str(REPO_ROOT / "output.csv"))),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        enable_text_cache=_bool("ENABLE_TEXT_CACHE", True),
    )
