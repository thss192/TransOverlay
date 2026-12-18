"""Build the configured translation backend (local Ollama or remote API)."""

from __future__ import annotations

from ..config import AppConfig
from .base import TranslationProvider
from .ollama import OllamaProvider
from .openai_compat import OpenAICompatibleProvider


def build_provider(config: AppConfig) -> TranslationProvider:
    if config.backend == "openai":
        from ..system.secrets import load_api_key

        return OpenAICompatibleProvider(
            config.remote_base_url, load_api_key(), config.remote_model
        )
    return OllamaProvider(config.base_url, config.model)
