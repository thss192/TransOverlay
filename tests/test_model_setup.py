from __future__ import annotations

from transoverlay.config import AppConfig
from transoverlay.ui.model_setup import ModelSetupDialog


def test_wizard_starts_with_ollama_guidance(qapp):
    dialog = ModelSetupDialog(AppConfig())
    assert dialog.ollama_panel.isVisibleTo(dialog)
    assert not dialog.remote_panel.isVisibleTo(dialog)
    assert dialog.model_combo.findData("qwen2.5:3b") >= 0
    dialog.reject()


def test_wizard_remote_panel_uses_saved_values(qapp):
    cfg = AppConfig(
        backend="openai",
        remote_base_url="https://api.example.com/v1",
        remote_model="example-chat",
    )
    dialog = ModelSetupDialog(cfg, "sk-example")
    assert dialog.remote_panel.isVisibleTo(dialog)
    assert not dialog.ollama_panel.isVisibleTo(dialog)
    assert dialog.remote_base_edit.text() == "https://api.example.com/v1"
    assert dialog.remote_model_edit.text() == "example-chat"
    assert dialog.remote_key_edit.text() == "sk-example"
    dialog.reject()
