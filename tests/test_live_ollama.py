"""Optional end-to-end tests against a running local Ollama.

Enable with:
    $env:TRANSOVERLAY_LIVE_TESTS = "1"
    $env:TRANSOVERLAY_LIVE_MODEL = "qwen2.5:0.5b"   # optional
    .venv\\Scripts\\python.exe -m pytest -q tests\\test_live_ollama.py
"""

from __future__ import annotations

import os

import pytest

from tests.helpers import FakeOcrEngine, dummy_image, wait_until
from transoverlay.ocr import OcrLine
from transoverlay.providers.ollama import OllamaProvider
from transoverlay.screen_translator import AutoTranslator
from transoverlay.workers import TranslationService

pytestmark = pytest.mark.skipif(
    os.environ.get("TRANSOVERLAY_LIVE_TESTS") != "1",
    reason="set TRANSOVERLAY_LIVE_TESTS=1 to run against the local Ollama server",
)


def _model() -> str:
    return os.environ.get("TRANSOVERLAY_LIVE_MODEL", "qwen2.5:0.5b")


def _translate_one_block(qapp, text: str, target_code: str) -> str:
    provider = OllamaProvider(requested_model=_model())
    service = TranslationService(provider)
    ocr = FakeOcrEngine([OcrLine(text, (0.10, 0.20, 0.80, 0.10), 0.99)])
    errors: list[str] = []
    translator = AutoTranslator(
        service,
        ocr,
        lambda: dummy_image(),
        target_code=target_code,
        scan_interval_ms=100000,
        retry_interval_ms=100000,
        ocr_error_interval_ms=100000,
    )
    translator.errorChanged.connect(errors.append)
    translator.start()
    try:
        assert wait_until(
            qapp,
            lambda: bool(translator.blocks)
            and translator.blocks[0].status in ("done", "error"),
            timeout=180.0,
        ), "translation did not finish in time"
        block = translator.blocks[0]
        assert block.status == "done", errors[-1] if errors else block.error
        return block.translation
    finally:
        translator.stop()
        service.cancel()


def test_live_tags_lists_models():
    models = OllamaProvider().list_models()
    assert models, "Ollama is running but has no models installed"
    assert any(m.name == _model() for m in models), f"{_model()} is not installed"


def test_live_block_english_to_simplified_chinese(qapp):
    result = _translate_one_block(qapp, "The early bird catches the worm.", "auto")
    assert result.strip()
    assert any("\u4e00" <= ch <= "\u9fff" for ch in result), result


def test_live_block_chinese_to_english(qapp):
    result = _translate_one_block(qapp, "今天的天气很好，我们一起去公园散步吧。", "en")
    assert any("a" <= ch.lower() <= "z" for ch in result), result
