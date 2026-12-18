from __future__ import annotations

import json

import pytest

from transoverlay.config import (
    DEFAULT_BASE_URL,
    AppConfig,
    ConfigStore,
    config_from_dict,
    normalize_base_url,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434"),
        (" http://127.0.0.1:11434/ ", "http://127.0.0.1:11434"),
        ("http://127.0.0.1:11434/api", "http://127.0.0.1:11434"),
        ("http://127.0.0.1:11434/api/", "http://127.0.0.1:11434"),
        ("https://gpu-box.local/ollama", "https://gpu-box.local/ollama"),
    ],
)
def test_normalize_base_url(value, expected):
    assert normalize_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "127.0.0.1:11434", "ftp://example.com", "http://", "http://host:bad-port", "http://host?x=1"],
)
def test_normalize_base_url_rejects_bad_values(value):
    with pytest.raises(ValueError):
        normalize_base_url(value)


def test_default_config():
    cfg = AppConfig()
    assert cfg.base_url == DEFAULT_BASE_URL
    assert cfg.model == ""
    assert cfg.target_language == "auto"
    assert cfg.hotkey == "Alt+Shift+T"
    assert cfg.restore_clipboard is True
    assert cfg.max_source_chars == 3000


def test_config_from_dict_sanitises_bad_fields():
    cfg = config_from_dict(
        {
            "base_url": "not a url",
            "model": "  qwen2.5:7b  ",
            "target_language": "klingon",
            "hotkey": "T",
            "restore_clipboard": "yes",
            "max_source_chars": 999999999,
            "unknown": 1,
        }
    )
    assert cfg.base_url == DEFAULT_BASE_URL
    assert cfg.model == "qwen2.5:7b"
    assert cfg.target_language == "auto"
    assert cfg.hotkey == "Alt+Shift+T"
    assert cfg.restore_clipboard is True
    assert cfg.max_source_chars == 12000


def test_config_from_dict_normalises_hotkey_and_accepts_valid_values():
    cfg = config_from_dict(
        {
            "base_url": "http://127.0.0.1:11434/api/",
            "model": "",
            "target_language": "ja",
            "hotkey": "shift+ctrl+alt+k",
            "restore_clipboard": False,
            "max_source_chars": 10,
        }
    )
    assert cfg.base_url == "http://127.0.0.1:11434"
    assert cfg.target_language == "ja"
    assert cfg.hotkey == "Ctrl+Alt+Shift+K"
    assert cfg.restore_clipboard is False
    assert cfg.max_source_chars == 200


def test_config_from_dict_non_dict_returns_defaults():
    assert config_from_dict(["not", "a", "dict"]) == AppConfig()
    assert config_from_dict(None) == AppConfig()


def test_store_roundtrip(tmp_path):
    path = tmp_path / "nested" / "config.json"
    store = ConfigStore(path)
    assert store.load() == AppConfig()
    cfg = AppConfig(
        base_url="http://127.0.0.1:11434",
        model="qwen2.5:7b",
        target_language="en",
        hotkey="Ctrl+Alt+K",
        restore_clipboard=False,
        max_source_chars=2500,
    )
    store.save(cfg)
    assert store.load() == cfg
    assert path.read_text(encoding="utf-8").endswith("\n")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "qwen2.5:7b"
    assert not path.with_name(path.name + ".tmp").exists()


def test_store_corrupt_json_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    assert ConfigStore(path).load() == AppConfig()


def test_store_wrong_json_type_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert ConfigStore(path).load() == AppConfig()
