from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from tests.helpers import FakeOcrEngine, FakeProvider, settle, wait_until
from transoverlay.app import ApplicationController
from transoverlay.config import AppConfig, ConfigStore
from transoverlay.providers.base import TranslationError
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.ui.text_translate import TextTranslateWindow
from transoverlay.workers import TranslationService


class _DummyListener(QObject):
    hotkeyPressed = Signal()

    def stop(self) -> None:
        pass


def test_text_window_translates_typed_text_and_streams(qapp):
    provider = FakeProvider(["你好，", "世界！"])
    window = TextTranslateWindow(TranslationService(provider), "zh-CN")
    window.show()
    window.source_edit.setPlainText("Hello world")
    window.translate_button.click()
    assert wait_until(qapp, lambda: not window._busy, 3.0)
    assert window.result_edit.toPlainText() == "你好，世界！"
    assert window.translate_button.isEnabled()
    assert window.copy_button.isEnabled()
    assert "已翻译" in window.status_label.text()
    assert provider.calls[0]["messages"][1]["content"] == "Hello world"
    assert "Simplified Chinese" in provider.calls[0]["messages"][0]["content"]
    window.shutdown()
    window.hide()
    window.deleteLater()
    settle(qapp, 0.03)


def test_text_window_empty_input_does_not_call_provider(qapp):
    provider = FakeProvider()
    window = TextTranslateWindow(TranslationService(provider), "auto")
    window.show()
    window.translate_button.click()
    assert provider.calls == []
    assert "输入" in window.status_label.text()
    assert window._busy is False
    window.shutdown()
    window.deleteLater()
    settle(qapp, 0.03)


def test_text_window_shows_translation_error(qapp):
    provider = FakeProvider(error=TranslationError("模型不可用", "请检查 Ollama。"))
    window = TextTranslateWindow(TranslationService(provider), "auto")
    window.show()
    window.source_edit.setPlainText("Hello")
    window.translate_button.click()
    assert wait_until(qapp, lambda: not window._busy, 3.0)
    assert "模型不可用" in window.status_label.text()
    assert window.result_edit.toPlainText() == ""
    assert window.translate_button.isEnabled()
    window.shutdown()
    window.deleteLater()
    settle(qapp, 0.03)


def test_text_window_copy_and_back_to_screen_button(qapp):
    provider = FakeProvider(["译文"])
    window = TextTranslateWindow(TranslationService(provider), "auto")
    signals = []
    window.screenModeRequested.connect(lambda: signals.append("screen"))
    window.show()
    window.source_edit.setPlainText("Text")
    window.translate_button.click()
    assert wait_until(qapp, lambda: not window._busy, 3.0)
    window.copy_button.click()
    assert qapp.clipboard().text() == "译文"
    window.screen_button.click()
    settle(qapp, 0.02)
    assert signals == ["screen"]
    window.shutdown()
    window.deleteLater()
    settle(qapp, 0.03)


def test_controller_switches_between_screen_and_text_modes(qapp, tmp_path):
    provider = FakeProvider()
    service = TranslationService(provider)
    cfg = AppConfig(model="fake-model")
    overlay = TranslationOverlay(
        cfg, service, ocr_engine=FakeOcrEngine([]), capture_fn=lambda: None
    )
    controller = ApplicationController(
        qapp, ConfigStore(tmp_path / "config.json"), cfg, service, overlay, _DummyListener()
    )
    overlay.show_window()
    settle(qapp, 0.04)
    overlay.text_mode_button.click()
    settle(qapp, 0.05)
    assert controller.text_dialog is not None
    assert controller.text_dialog.isVisible()
    assert not overlay.isVisible()
    controller.text_dialog.screen_button.click()
    settle(qapp, 0.05)
    assert overlay.isVisible()
    assert not controller.text_dialog.isVisible()
    controller.shutdown()
    overlay.deleteLater()
    settle(qapp, 0.03)
