from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from tests.helpers import FakeOcrEngine, FakeProvider, dummy_image, settle, wait_until
from transoverlay.config import AppConfig
from transoverlay.ocr import OcrError, OcrLine
from transoverlay.providers.base import TranslationError
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.workers import TranslationService

DEFAULT_LINE = OcrLine("Hello world", (0.10, 0.20, 0.50, 0.10), 0.99)


@pytest.fixture
def make_overlay(qapp):
    created = []

    def _make(provider=None, lines=None, ocr_error=None, config=None):
        provider = provider or FakeProvider()
        ocr = FakeOcrEngine(
            lines if lines is not None else [DEFAULT_LINE],
            error=ocr_error,
        )
        service = TranslationService(provider)
        cfg = config or AppConfig(model=provider.model)
        overlay = TranslationOverlay(
            cfg,
            service,
            ocr_engine=ocr,
            capture_fn=lambda: dummy_image(),
            scan_interval_ms=40,
            retry_interval_ms=100,
            ocr_error_interval_ms=100,
        )
        created.append((overlay, service))
        return overlay, service, provider, ocr, cfg

    yield _make
    for overlay, service in created:
        overlay.shutdown()
        service.cancel()
        overlay.deleteLater()
    settle(qapp, 0.08)


def _action_for(overlay: TranslationOverlay, code: str):
    for action in overlay.target_menu.actions():
        if action.data() == code:
            return action
    raise AssertionError(f"no target action for {code}")


def _all_done(overlay: TranslationOverlay, count: int = 1) -> bool:
    blocks = overlay._blocks
    return len(blocks) == count and all(block.status == "done" for block in blocks)


def test_show_window_auto_ocr_and_translate(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    assert overlay.isVisible()
    assert wait_until(
        qapp,
        lambda: _all_done(overlay) and "已自动翻译 1 段" in overlay._status_text,
        5.0,
    )
    settle(qapp, 0.03)
    block = overlay._blocks[0]
    assert block.source == "Hello world"
    assert block.translation == "你好，世界！"
    assert block.rect == DEFAULT_LINE.rect
    assert block.status == "done"
    assert overlay.canvas._blocks[0].status == "done"
    assert overlay.copy_button.isEnabled()
    assert overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert ocr.calls >= 1
    assert len(provider.calls) == 1
    messages = provider.calls[0]["messages"]
    assert messages[1]["content"] == "Hello world"
    assert "Simplified Chinese" in messages[0]["content"]
    assert overlay.target_button.text().startswith("自动")

    # Scanning continues, but unchanged screen text must not be re-translated.
    calls_before = len(provider.calls)
    ocr_calls_before = ocr.calls
    assert wait_until(qapp, lambda: ocr.calls >= ocr_calls_before + 2, 3.0)
    assert len(provider.calls) == calls_before
    assert overlay._blocks[0].status == "done"


def test_empty_ocr_result_shows_hint_and_recovers(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay(lines=[])
    overlay.show_window()
    assert wait_until(qapp, lambda: "未识别到文字" in overlay._status_text, 3.0)
    assert overlay._blocks == []
    assert not overlay.copy_button.isEnabled()
    assert overlay.canvas._error == ""
    assert overlay.isVisible()

    ocr.lines = [DEFAULT_LINE]
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay._blocks[0].translation == "你好，世界！"
    assert len(provider.calls) == 1


def test_translation_error_is_shown_and_auto_retried(qapp, make_overlay):
    provider = FakeProvider(error=TranslationError("无法连接到本地 Ollama 服务", "请启动 Ollama。"))
    overlay, _service, provider, _ocr, _cfg = make_overlay(provider)
    overlay.show_window()
    assert wait_until(
        qapp,
        lambda: bool(overlay._blocks) and overlay._blocks[0].status == "error",
        3.0,
    )
    assert "无法连接到本地 Ollama 服务" in overlay.canvas._error
    assert "请启动 Ollama" in overlay.canvas._error
    assert wait_until(qapp, lambda: "翻译失败" in overlay._status_text, 2.0)
    assert not overlay.copy_button.isEnabled()
    provider.error = None
    provider.pieces = ["恢复成功"]
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay._blocks[0].translation == "恢复成功"
    assert overlay.canvas._error == ""
    assert "已自动翻译" in overlay._status_text
    assert overlay.copy_button.isEnabled()


def test_ocr_error_is_shown_and_auto_retried(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay(
        ocr_error=OcrError("OCR 引擎初始化失败", "请检查依赖。")
    )
    overlay.show_window()
    assert wait_until(qapp, lambda: "OCR 引擎初始化失败" in overlay.canvas._error, 3.0)
    assert "屏幕文字识别失败" in overlay._status_text
    assert overlay._blocks == []

    ocr.error = None
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay.canvas._error == ""
    assert overlay._blocks[0].translation == "你好，世界！"
    assert len(provider.calls) == 1


def test_changing_target_language_retranslates_all_blocks(qapp, make_overlay):
    overlay, _service, provider, _ocr, cfg = make_overlay(FakeProvider(["こんにちは"]))
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    _action_for(overlay, "ja").trigger()
    assert cfg.target_language == "ja"
    assert "日本語" in overlay.target_button.text()
    assert wait_until(qapp, lambda: len(provider.calls) >= 2 and _all_done(overlay), 3.0)
    assert "Japanese" in provider.calls[-1]["messages"][0]["content"]
    assert overlay._blocks[0].translation == "こんにちは"


def test_retranslate_all_with_new_target_code(qapp, make_overlay):
    overlay, _service, provider, _ocr, cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.retranslate_all("en")
    assert cfg.target_language == "en"
    assert wait_until(qapp, lambda: len(provider.calls) >= 2 and _all_done(overlay), 3.0)
    assert "into English" in provider.calls[-1]["messages"][0]["content"]
    assert "English" in overlay.target_button.text()


def test_pause_button_stops_scanning_and_resume_picks_up_changes(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.pause_button.click()
    assert overlay._user_paused is True
    assert overlay._translator.paused is True
    settle(qapp, 0.10)
    calls_at_pause = ocr.calls
    total_translations = len(provider.calls)
    ocr.lines = [OcrLine("New sentence while paused", (0.1, 0.2, 0.6, 0.1), 0.99)]
    settle(qapp, 0.18)
    assert ocr.calls == calls_at_pause
    assert len(provider.calls) == total_translations
    assert overlay._blocks[0].source == "Hello world"
    assert "已暂停扫描" in overlay._status_text

    overlay.pause_button.click()
    assert overlay._user_paused is False
    assert wait_until(
        qapp,
        lambda: overlay._blocks[0].source == "New sentence while paused"
        and overlay._blocks[0].status == "done",
        3.0,
    )
    assert len(provider.calls) == total_translations + 1


def test_hide_window_pauses_scanning_and_show_resumes(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.hide_window()
    assert not overlay.isVisible()
    assert overlay._translator.paused is True
    settle(qapp, 0.08)
    calls_at_hide = ocr.calls
    ocr.lines = [OcrLine("Changed behind hidden window", (0.1, 0.3, 0.6, 0.1), 0.99)]
    settle(qapp, 0.15)
    assert ocr.calls == calls_at_hide
    assert len(provider.calls) == 1

    overlay.show_window()
    assert overlay.isVisible()
    assert wait_until(
        qapp,
        lambda: overlay._blocks
        and overlay._blocks[0].source == "Changed behind hidden window"
        and overlay._blocks[0].status == "done",
        3.0,
    )
    assert len(provider.calls) == 2


def test_copy_button_copies_all_done_translations(qapp, make_overlay):
    overlay, _service, _provider, _ocr, _cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.copy_button.click()
    assert QGuiApplication.clipboard().text() == "你好，世界！"
    assert overlay.copy_button.toolTip() == "已复制全部译文"
    settle(qapp, 0.03)
    assert overlay.copy_button.isEnabled()


def test_geometry_is_persisted_to_config_on_flush(qapp, make_overlay):
    overlay, _service, _provider, _ocr, cfg = make_overlay()
    changed = []
    overlay.configChanged.connect(lambda: changed.append(True))
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    settle(qapp, 0.04)  # let the singleShot enable geometry tracking
    overlay.resize(500, 333)
    overlay.move(123, 145)
    settle(qapp, 0.02)
    overlay.flush_geometry()
    assert (cfg.window_width, cfg.window_height) == (500, 333)
    assert (cfg.window_x, cfg.window_y) == (123, 145)
    assert changed


def test_apply_config_updates_result_opacity_and_target_label(qapp, make_overlay):
    overlay, _service, provider, _ocr, cfg = make_overlay()
    overlay.apply_config(replace(cfg, result_opacity=42, target_language="ko"))
    assert overlay.canvas._result_opacity == 42
    assert "한국어" in overlay.target_button.text()
    assert provider.calls == []


def test_keyboard_shortcuts_hide_and_copy(qapp, make_overlay):
    overlay, _service, _provider, _ocr, _cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    settle(qapp, 0.03)
    QTest.keyClick(
        overlay,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    settle(qapp, 0.03)
    assert QGuiApplication.clipboard().text() == "你好，世界！"
    QTest.keyClick(overlay, Qt.Key.Key_Escape)
    settle(qapp, 0.05)
    assert not overlay.isVisible()


def test_custom_capture_fn_is_used_and_blinded_canvas_never_used(qapp, make_overlay):
    overlay, _service, _provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert ocr.calls >= 1
    assert overlay.canvas._blinded is False
    assert overlay._capture_excluded is False  # offscreen platform has no HWND capture exclusion
