"""Optional end-to-end tests against a running local Ollama.

Enable with:
    $env:TRANSOVERLAY_LIVE_TESTS = "1"
    $env:TRANSOVERLAY_LIVE_MODEL = "qwen2.5:0.5b"   # optional
    .venv\\Scripts\\python.exe -m pytest -q tests\\test_live_ollama.py
"""

from __future__ import annotations

import os

import pytest

from tests.helpers import settle, wait_until
from transoverlay.config import AppConfig
from transoverlay.providers.ollama import OllamaProvider
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.workers import TranslationService

pytestmark = pytest.mark.skipif(
    os.environ.get("TRANSOVERLAY_LIVE_TESTS") != "1",
    reason="set TRANSOVERLAY_LIVE_TESTS=1 to run against the local Ollama server",
)


def _model() -> str:
    return os.environ.get("TRANSOVERLAY_LIVE_MODEL", "qwen2.5:0.5b")


def test_live_tags_lists_models():
    models = OllamaProvider().list_models()
    assert models, "Ollama is running but has no models installed"
    assert any(m.name == _model() for m in models), f"{_model()} is not installed"


def test_live_overlay_translates_english_to_chinese(qapp):
    provider = OllamaProvider(requested_model=_model())
    service = TranslationService(provider)
    config = AppConfig(model=_model())
    overlay = TranslationOverlay(config, service)
    try:
        overlay.show_for_text("The early bird catches the worm.")
        reached_terminal = wait_until(
            qapp, lambda: overlay.state in ("done", "error"), timeout=180.0
        )
        assert reached_terminal, "translation did not finish in time"
        assert overlay.state == "done", f"{overlay.error_title.text()} {overlay.error_hint.text()}"
        result = overlay.result_edit.toPlainText()
        assert result.strip()
        assert any("\u4e00" <= ch <= "\u9fff" for ch in result), result
        assert overlay.direction_chip.text() == "→ 简体中文"
    finally:
        overlay.dismiss()
        overlay.deleteLater()
        settle(qapp, 0.05)


def test_live_overlay_translates_chinese_to_english(qapp):
    provider = OllamaProvider(requested_model=_model())
    service = TranslationService(provider)
    config = AppConfig(model=_model(), target_language="en")
    overlay = TranslationOverlay(config, service)
    try:
        overlay.show_for_text("今天的天气很好，我们一起去公园散步吧。")
        reached_terminal = wait_until(
            qapp, lambda: overlay.state in ("done", "error"), timeout=180.0
        )
        assert reached_terminal, "translation did not finish in time"
        assert overlay.state == "done", f"{overlay.error_title.text()} {overlay.error_hint.text()}"
        result = overlay.result_edit.toPlainText()
        assert any("a" <= ch.lower() <= "z" for ch in result), result
        assert overlay.direction_chip.text() == "→ English"
    finally:
        overlay.dismiss()
        overlay.deleteLater()
        settle(qapp, 0.05)
