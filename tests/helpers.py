from __future__ import annotations

import threading
import time
from collections.abc import Callable

from PySide6.QtGui import QColor, QImage

from transoverlay.providers.base import (
    ModelInfo,
    TranslationCancelled,
    TranslationProvider,
)


class FakeProvider(TranslationProvider):
    """In-process provider used to exercise the overlay without a model."""

    def __init__(
        self,
        pieces: list[str] | tuple[str, ...] = ("你好，", "世界！"),
        model: str = "fake-model",
        error: Exception | None = None,
        delay: float = 0.0,
    ) -> None:
        self.pieces = list(pieces)
        self.model = model
        self.error = error
        self.delay = delay
        self.calls: list[dict] = []
        self.started = threading.Event()

    def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(self.model, 123_000_000, "1B", "Q4")]

    def resolve_model(self) -> str:
        return self.model

    def chat_stream(self, model, messages, cancel):
        self.calls.append({"model": model, "messages": messages})
        if self.error is not None:
            raise self.error
        self.started.set()
        for piece in self.pieces:
            if cancel.is_set():
                raise TranslationCancelled()
            if self.delay:
                time.sleep(self.delay)
            if cancel.is_set():
                raise TranslationCancelled()
            yield piece


class FakeOcrEngine:
    """Scriptable OCR engine: returns preset lines, optionally raising an error."""

    def __init__(self, lines=None, error: Exception | None = None) -> None:
        self.lines = list(lines or [])
        self.error = error
        self.calls = 0

    def recognize(self, image, progress=None):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return list(self.lines)


def dummy_image(width: int = 320, height: int = 180) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#F2F5FA"))
    return image


def wait_until(app, predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


def settle(app, seconds: float = 0.05) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
