from __future__ import annotations

import json

import pytest

from transoverlay.config import (
    DEFAULT_BASE_URL,
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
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
    assert cfg.max_source_chars == 3000
    assert not hasattr(cfg, "result_opacity")  # legacy field from older builds
    assert cfg.window_x is None and cfg.window_y is None
    assert cfg.window_width == DEFAULT_WINDOW_WIDTH == 620
    assert cfg.window_height == DEFAULT_WINDOW_HEIGHT == 380


def test_config_from_dict_sanitises_bad_fields():
    cfg = config_from_dict(
        {
            "base_url": "not a url",
            "model": "  qwen2.5:7b  ",
            "target_language": "klingon",
            "hotkey": "T",
            "restore_clipboard": False,  # field from the old selection-capture version: ignored
            "max_source_chars": 999999999,
            "window_x": "abc",
            "window_y": True,
            "window_width": -50,
            "window_height": 999999,
            "unknown": 1,
        }
    )
    assert cfg.base_url == DEFAULT_BASE_URL
    assert cfg.model == "qwen2.5:7b"
    assert cfg.target_language == "auto"
    assert cfg.hotkey == "Alt+Shift+T"
    assert cfg.max_source_chars == 12000
    assert cfg.window_x is None and cfg.window_y is None
    assert cfg.window_width == MIN_WINDOW_WIDTH
    assert cfg.window_height == 1600
    assert not hasattr(cfg, "restore_clipboard")


def test_config_from_dict_normalises_valid_values():
    cfg = config_from_dict(
        {
            "base_url": "http://127.0.0.1:11434/api/",
            "model": "",
            "target_language": "ja",
            "hotkey": "shift+ctrl+alt+k",
            "max_source_chars": 10,
            "window_x": -120,
            "window_y": 24,
            "window_width": 700,
            "window_height": 420,
        }
    )
    assert cfg.base_url == "http://127.0.0.1:11434"
    assert cfg.target_language == "ja"
    assert cfg.hotkey == "Ctrl+Alt+Shift+K"
    assert cfg.max_source_chars == 200
    assert (cfg.window_x, cfg.window_y) == (-120, 24)
    assert (cfg.window_width, cfg.window_height) == (700, 420)


def test_window_geometry_is_clamped():
    assert config_from_dict({"window_height": 10}).window_height == MIN_WINDOW_HEIGHT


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
        max_source_chars=2500,
        window_x=-100,
        window_y=30,
        window_width=700,
        window_height=420,
    )
    store.save(cfg)
    assert store.load() == cfg
    assert path.read_text(encoding="utf-8").endswith("\n")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "qwen2.5:7b"
    assert data["window_x"] == -100
    assert "restore_clipboard" not in data
    assert not path.with_name(path.name + ".tmp").exists()


def test_store_corrupt_json_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{not json", encoding="utf-8")
    assert ConfigStore(path).load() == AppConfig()


def test_store_wrong_json_type_falls_back_to_defaults(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert ConfigStore(path).load() == AppConfig()


def test_remote_backend_fields_roundtrip(tmp_path):
    path = tmp_path / "config.json"
    cfg = AppConfig(
        backend="openai",
        remote_base_url="https://api.example.com/v1",
        remote_model="example-chat",
    )
    ConfigStore(path).save(cfg)
    loaded = ConfigStore(path).load()
    assert loaded.backend == "openai"
    assert loaded.remote_base_url == "https://api.example.com/v1"
    assert loaded.remote_model == "example-chat"


def test_config_rejects_unknown_backend_and_bad_remote_fields():
    cfg = config_from_dict(
        {"backend": "evil", "remote_base_url": "ftp://bad", "remote_model": "  my-model  "}
    )
    assert cfg.backend == "ollama"
    assert cfg.remote_base_url == "https://api.deepseek.com/v1"
    assert cfg.remote_model == "my-model"


def test_config_normalises_remote_base_url():
    cfg = config_from_dict({"backend": "openai", "remote_base_url": "https://x.test/v1/chat/completions/"})
    assert cfg.backend == "openai"
    assert cfg.remote_base_url == "https://x.test/v1"
