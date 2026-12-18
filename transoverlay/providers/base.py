"""Provider-agnostic contracts for local translation backends."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelInfo:
    name: str
    size_bytes: int = 0
    parameter_size: str = ""
    quantization: str = ""

    @property
    def size_text(self) -> str:
        if self.size_bytes <= 0:
            return ""
        value = self.size_bytes / 1_000_000_000
        return f"{value:.1f} GB" if value >= 1 else f"{value * 1000:.0f} MB"

    @property
    def summary(self) -> str:
        extras = [part for part in (self.size_text, self.quantization) if part]
        return " · ".join(extras)


class TranslationError(Exception):
    """A failure that can be shown to the user as message + actionable hint."""

    def __init__(self, message: str, hint: str = "", code: str = "") -> None:
        super().__init__(f"{message} {hint}".strip())
        self.message = message
        self.hint = hint
        # Optional machine-readable reason (e.g. no_models, service_unreachable,
        # remote_auth).  The UI uses it to decide which setup guide to open.
        self.code = code


class TranslationCancelled(Exception):
    """Raised internally when the user replaces or dismisses a request."""


class TranslationProvider(ABC):
    """A local chat-completion backend.

    ``chat_stream`` yields text deltas as they arrive.  Implementations should
    raise :class:`TranslationError` for failures a user can act on, and
    :class:`TranslationCancelled` when ``cancel`` was set.
    """

    @abstractmethod
    def list_models(self) -> list[ModelInfo]:
        ...

    @abstractmethod
    def resolve_model(self) -> str:
        ...

    @abstractmethod
    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        cancel: threading.Event,
    ) -> Iterator[str]:
        ...
