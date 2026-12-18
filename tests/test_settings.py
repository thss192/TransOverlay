from __future__ import annotations

import pytest
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QDialog

from tests.helpers import settle
from transoverlay.config import AppConfig
from transoverlay.providers.base import ModelInfo
from transoverlay.ui.settings import SettingsDialog


@pytest.fixture
def dialog(qapp):
    created = []

    def _make(config: AppConfig | None = None):
        instance = SettingsDialog(config or AppConfig())
        created.append(instance)
        return instance

    yield _make
    for instance in created:
        instance.close()
        instance.deleteLater()
    settle(qapp, 0.05)


def test_dialog_prefills_existing_config(qapp, dialog):
    cfg = AppConfig(
        base_url="http://127.0.0.1:11434",
        model="qwen2.5:7b",
        target_language="ja",
        hotkey="Ctrl+Alt+K",
        restore_clipboard=False,
    )
    d = dialog(cfg)
    assert d.base_url_edit.text() == cfg.base_url
    assert d.model_edit.text() == "qwen2.5:7b"
    assert "日本語" in d.target_button.text()
    assert d.hotkey_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText) == "Ctrl+Alt+K"
    assert d.restore_checkbox.isChecked() is False
    assert d.error_label.isHidden()
    assert d.result_config() is None
    # Probe only starts when the dialog is actually shown.
    assert d.probe_label.text() == "尚未检测本地模型。"


def test_save_validates_invalid_url(qapp, dialog):
    d = dialog()
    d.base_url_edit.setText("ftp://example")
    d._try_save()
    assert d.result_config() is None
    assert d.result() != QDialog.DialogCode.Accepted
    assert not d.error_label.isHidden()
    assert "http://" in d.error_label.text()
    assert not d.error_label.isHidden()


def test_save_validates_hotkey(qapp, dialog):
    d = dialog()
    d.hotkey_edit.setKeySequence("T")
    d._try_save()
    assert d.result_config() is None
    assert not d.error_label.isHidden()
    assert "快捷键无效" in d.error_label.text()
    assert "修饰键" in d.error_label.text()
    d.hotkey_edit.setKeySequence("")
    d._try_save()
    assert d.result_config() is None
    assert "快捷键无效" in d.error_label.text()


def test_save_normalises_and_returns_new_config(qapp, dialog):
    original = AppConfig(hotkey="Alt+Shift+T")
    d = dialog(original)
    d.base_url_edit.setText("http://127.0.0.1:11434/api/")
    d.model_edit.setText("  qwen2.5:7b  ")
    d.hotkey_edit.setKeySequence("Ctrl+Alt+K")
    d.restore_checkbox.setChecked(False)
    d._on_target_chosen("en")
    assert "English" in d.target_button.text()
    d._try_save()
    result = d.result_config()
    assert result is not None
    assert d.result() == QDialog.DialogCode.Accepted
    assert result.base_url == "http://127.0.0.1:11434"
    assert result.model == "qwen2.5:7b"
    assert result.target_language == "en"
    assert result.hotkey == "Ctrl+Alt+K"
    assert result.restore_clipboard is False
    # The original config object passed in must not be mutated.
    assert original.hotkey == "Alt+Shift+T"
    assert original.target_language == "auto"


def test_error_clears_when_fields_are_edited(qapp, dialog):
    d = dialog()
    d.hotkey_edit.setKeySequence("T")
    d._try_save()
    assert not d.error_label.isHidden()
    # keySequenceChanged fires for programmatic changes too.
    d.hotkey_edit.setKeySequence("Ctrl+Alt+L")
    assert d.error_label.isHidden()
    d._try_save()
    assert d.result_config().hotkey == "Ctrl+Alt+L"


def test_probe_results_populate_model_menu_and_status(qapp, dialog):
    d = dialog()
    models = [
        ModelInfo("qwen2.5:0.5b", 397_807_936, "0.5B", "Q4_K_M"),
        ModelInfo("qwen2.5:7b", 4_683_073_184, "7.6B", "Q4_K_M"),
    ]
    d._on_probe_finished(d._probe_id, models, "")
    assert d.model_pick_button.isEnabled()
    assert "已连接 Ollama" in d.probe_label.text()
    assert "2 个模型" in d.probe_label.text()
    assert "qwen2.5:7b" in d.probe_label.text()
    assert "#6FDDA9" in d.probe_label.styleSheet()
    labels = [action.text() for action in d._model_menu.actions()]
    assert any("qwen2.5:7b" in label for label in labels)
    assert any("Q4_K_M" in label for label in labels)


def test_probe_failure_is_reported(qapp, dialog):
    d = dialog()
    d._on_probe_finished(d._probe_id, [], "无法连接到本地 Ollama 服务 请确认 Ollama 正在运行。")
    assert not d.model_pick_button.isEnabled()
    assert "无法连接" in d.probe_label.text()
    assert "#FF9CA5" in d.probe_label.styleSheet()
    actions = d._model_menu.actions()
    assert len(actions) == 1 and not actions[0].isEnabled()


def test_probe_with_no_models_warns(qapp, dialog):
    d = dialog()
    d._on_probe_finished(d._probe_id, [], "")
    assert not d.model_pick_button.isEnabled()
    assert "还没有模型" in d.probe_label.text()
    assert "ollama pull qwen2.5:7b" in d.probe_label.text()


def test_stale_probe_results_are_ignored(qapp, dialog):
    d = dialog()
    stale_id = d._probe_id
    d._probe_id += 1
    d._on_probe_finished(stale_id, [ModelInfo("old:1b")], "")
    assert d.probe_label.text() == "尚未检测本地模型。"
    assert not d.model_pick_button.isEnabled()


def test_editing_url_invalidates_models(qapp, dialog):
    d = dialog()
    d._on_probe_finished(d._probe_id, [ModelInfo("qwen2.5:7b", parameter_size="7.6B")], "")
    assert d.model_pick_button.isEnabled()
    old_id = d._probe_id
    d.base_url_edit.setText("http://127.0.0.1:11434/")
    d.base_url_edit.textEdited.emit(d.base_url_edit.text())
    assert d._probe_id != old_id
    assert not d.model_pick_button.isEnabled()
    assert "重新检测" in d.probe_label.text() or "服务地址已修改" in d.probe_label.text()
