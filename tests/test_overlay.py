from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from tests.helpers import FakeProvider, settle, wait_until
from transoverlay.config import AppConfig
from transoverlay.providers.base import TranslationError
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.workers import TranslationService


@pytest.fixture
def make_overlay(qapp):
    created = []

    def _make(provider=None, config=None):
        provider = provider or FakeProvider()
        service = TranslationService(provider)
        cfg = config or AppConfig(model=provider.model)
        overlay = TranslationOverlay(cfg, service)
        created.append((overlay, service))
        return overlay, service, provider, cfg

    yield _make
    for overlay, service in created:
        overlay.dismiss()
        service.cancel()
        overlay.deleteLater()
    settle(qapp, 0.08)


def _action_for(overlay: TranslationOverlay, code: str):
    for action in overlay.target_menu.actions():
        if action.data() == code:
            return action
    raise AssertionError(f"no target action for {code}")


def test_show_for_text_streams_result_and_updates_chrome(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_for_text("Hello world")
    assert wait_until(qapp, lambda: overlay.state == "done")
    settle(qapp, 0.03)
    assert overlay.result_edit.toPlainText() == "你好，世界！"
    assert overlay.result_edit.isReadOnly()
    assert overlay.result_edit.isVisible()
    assert not overlay.empty_label.isVisible()
    assert not overlay.loading_widget.isVisible()
    assert not overlay.error_panel.isVisible()
    assert overlay.model_label.text() == "本地模型 · fake-model"
    assert overlay.direction_chip.text() == "→ 简体中文"
    assert overlay.direction_chip.isVisible()
    assert overlay.copy_button.isEnabled()
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "重新翻译"
    assert "耗时" in overlay.metrics_label.text()
    assert overlay.hint_label.text().endswith("字")
    assert not overlay.spinner._timer.isActive()
    assert overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert len(provider.calls) == 1
    messages = provider.calls[0]["messages"]
    assert messages[1]["content"] == "Hello world"
    assert "Simplified Chinese" in messages[0]["content"]


def test_chinese_source_auto_translates_to_english(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay(FakeProvider(["Hello, world!"]))
    overlay.show_for_text("你好，世界！")
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert overlay.result_edit.toPlainText() == "Hello, world!"
    assert overlay.direction_chip.text() == "→ English"
    assert "into English" in provider.calls[0]["messages"][0]["content"]


def test_changing_target_retranslates_with_new_language(qapp, make_overlay):
    overlay, _service, provider, cfg = make_overlay(FakeProvider(["こんにちは"]))
    overlay.show_for_text("Hello world")
    assert wait_until(qapp, lambda: overlay.state == "done")
    _action_for(overlay, "ja").trigger()
    assert cfg.target_language == "ja"
    assert "日本語" in overlay.target_button.text()
    assert wait_until(qapp, lambda: len(provider.calls) == 2 and overlay.state == "done")
    assert "Japanese" in provider.calls[-1]["messages"][0]["content"]
    assert overlay.direction_chip.text() == "→ 日本語"
    assert overlay.result_edit.toPlainText() == "こんにちは"


def test_error_panel_and_retry(qapp, make_overlay):
    provider = FakeProvider(error=TranslationError("无法连接到本地 Ollama 服务", "请确认 Ollama 正在运行。"))
    overlay, _service, provider, _cfg = make_overlay(provider)
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "error")
    settle(qapp, 0.03)
    assert overlay.error_panel.isVisible()
    assert overlay.error_title.text() == "无法连接到本地 Ollama 服务"
    assert overlay.error_hint.text() == "请确认 Ollama 正在运行。"
    assert not overlay.result_edit.isVisible()
    assert not overlay.loading_widget.isVisible()
    assert not overlay.copy_button.isEnabled()
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    # The provider resolved its model before the streaming call failed.
    assert overlay.model_label.text() == "本地模型 · fake-model"
    assert not overlay.spinner._timer.isActive()

    provider.error = None
    provider.pieces = ["重试成功"]
    overlay.retry_button.click()
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert overlay.result_edit.toPlainText() == "重试成功"
    assert not overlay.error_panel.isVisible()
    assert overlay.copy_button.isEnabled()


def test_reasoning_tags_never_reach_the_overlay(qapp, make_overlay):
    provider = FakeProvider(["<think>private thoughts</think>", "真正的译文"])
    overlay, _service, _provider, _cfg = make_overlay(provider)
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert overlay.result_edit.toPlainText() == "真正的译文"
    assert "private" not in overlay.result_edit.toPlainText()


def test_manual_mode_requires_input_then_translates(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_manual()
    settle(qapp, 0.03)
    assert overlay.state == "idle"
    assert overlay.isVisible()
    assert not overlay.has_source()
    assert overlay.empty_label.isVisible()
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"

    overlay.retranslate_current()
    assert "请输入要翻译的文本" in overlay.hint_label.text()
    assert provider.calls == []

    overlay.source_edit.setPlainText("Hello manual")
    assert wait_until(qapp, lambda: "Hello manual" in overlay.source_edit.toPlainText())
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert provider.calls[0]["messages"][1]["content"] == "Hello manual"
    assert overlay.result_edit.toPlainText() == "你好，世界！"


def test_keyboard_shortcuts_translate_copy_and_hide(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay(FakeProvider(["键盘译文"]))
    overlay.show_manual()
    settle(qapp, 0.04)
    overlay.source_edit.setPlainText("Hello from the keyboard")
    QTest.keyClick(
        overlay.source_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier
    )
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert overlay.result_edit.toPlainText() == "键盘译文"
    assert provider.calls[-1]["messages"][1]["content"] == "Hello from the keyboard"

    QTest.keyClick(
        overlay.source_edit,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    settle(qapp, 0.03)
    assert QGuiApplication.clipboard().text() == "键盘译文"

    QTest.keyClick(overlay.source_edit, Qt.Key.Key_Escape)
    settle(qapp, 0.03)
    assert not overlay.isVisible()


def test_editing_source_marks_result_stale_and_ctrl_enter_style_retranslation(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "done")
    overlay.source_edit.setPlainText("Changed text")
    settle(qapp, 0.03)
    assert overlay.state == "done"
    assert "内容已修改" in overlay.hint_label.text()
    assert overlay.translate_button.text() == "重新翻译"
    assert len(provider.calls) == 1

    overlay.retranslate_current()
    assert wait_until(qapp, lambda: len(provider.calls) == 2 and overlay.state == "done")
    assert provider.calls[-1]["messages"][1]["content"] == "Changed text"
    assert "内容已修改" not in overlay.hint_label.text()


def test_clearing_source_resets_previous_result(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "done")
    overlay.source_edit.setPlainText("")
    settle(qapp, 0.03)
    assert overlay.state == "idle"
    assert not overlay.has_source()
    assert overlay.empty_label.isVisible()
    assert not overlay.copy_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert len(provider.calls) == 1


def test_long_source_is_limited_with_a_visible_warning(qapp, make_overlay):
    config = AppConfig(model="fake-model", max_source_chars=20)
    provider = FakeProvider(["ok"])
    overlay, _service, provider, _cfg = make_overlay(provider, config)
    overlay.show_for_text("x" * 35)
    assert wait_until(qapp, lambda: overlay.state == "done")
    sent = provider.calls[0]["messages"][1]["content"]
    assert len(sent) == 20
    assert "仅翻译前 20 字" in overlay.hint_label.text()
    assert "E3AD61" in overlay.hint_label.styleSheet()
    assert overlay.source_edit.toPlainText() == "x" * 35
    assert overlay.result_edit.toPlainText() == "ok"


def test_copy_button_and_shortcut_clipboard(qapp, make_overlay):
    overlay, _service, _provider, _cfg = make_overlay(FakeProvider(["最终译文"]))
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "done")
    overlay.copy_translation()
    assert QGuiApplication.clipboard().text() == "最终译文"
    assert overlay.copy_button.text() == "已复制"
    settle(qapp, 0.03)
    assert overlay.copy_button.isEnabled()


def test_apply_config_updates_target_button_without_starting_request(qapp, make_overlay):
    overlay, _service, provider, cfg = make_overlay()
    overlay.apply_config(replace(cfg, target_language="ko"))
    assert "한국어" in overlay.target_button.text()
    assert provider.calls == []
    assert overlay.isVisible() is False


def test_cancel_translation_resets_to_empty_state(qapp, make_overlay):
    overlay, _service, _provider, _cfg = make_overlay(FakeProvider(["partial"], delay=0.02))
    overlay.show_for_text("Hello")
    assert wait_until(qapp, lambda: overlay.state == "loading")
    overlay.cancel_translation(reset_ui=True)
    settle(qapp, 0.06)
    assert overlay.state == "idle"
    assert overlay.empty_label.isVisible()
    assert not overlay.loading_widget.isVisible()
    assert not overlay.copy_button.isEnabled()
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert overlay.height() < 700


def test_loading_state_disables_duplicate_click(qapp, make_overlay):
    provider = FakeProvider(["a", "b"], delay=0.08)
    overlay, _service, _provider, _cfg = make_overlay(provider)
    overlay.show_for_text("Hello")
    settle(qapp, 0.01)
    assert overlay.state == "loading"
    assert overlay.loading_widget.isVisible()
    assert not overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译中…"
    overlay.retranslate_current()  # ignored while a request is active
    assert wait_until(qapp, lambda: overlay.state == "done")
    assert len(provider.calls) == 1


def test_capture_failed_opens_manual_overlay_with_hint(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_capture_failed("未获取到选中文本。")
    settle(qapp, 0.03)
    assert overlay.isVisible()
    assert overlay.state == "idle"
    assert not overlay.has_source()
    assert "未获取到选中文本" in overlay.hint_label.text()
    assert "E3AD61" in overlay.hint_label.styleSheet()
    assert provider.calls == []


def test_show_for_empty_text_falls_back_to_manual(qapp, make_overlay):
    overlay, _service, provider, _cfg = make_overlay()
    overlay.show_for_text("   ")
    settle(qapp, 0.03)
    assert overlay.isVisible()
    assert overlay.state == "idle"
    assert not overlay.has_source()
    assert provider.calls == []
