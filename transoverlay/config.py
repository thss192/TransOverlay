"""Application configuration and its small JSON store."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import urlsplit

from .languages import AUTO, VALID_TARGET_CODES
from .paths import config_dir
from .providers.ollama import DEFAULT_BASE_URL
from .providers.openai_compat import (
    DEFAULT_REMOTE_BASE_URL,
    DEFAULT_REMOTE_MODEL,
    normalize_remote_base_url,
)
from .system.hotkeys import HotkeyError, parse_hotkey

logger = logging.getLogger(__name__)

DEFAULT_HOTKEY = "Alt+Shift+T"
DEFAULT_MAX_SOURCE_CHARS = 3000
DEFAULT_WINDOW_WIDTH = 620
DEFAULT_WINDOW_HEIGHT = 380
MIN_WINDOW_WIDTH = 600
MIN_WINDOW_HEIGHT = 220


def normalize_base_url(value: str) -> str:
    """Validate and normalise an Ollama root URL, or raise ValueError."""
    if not isinstance(value, str):
        raise TypeError("服务地址必须是文本")
    url = value.strip().rstrip("/")
    if url.endswith("/api"):
        url = url[:-4].rstrip("/")
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError as exc:
        raise ValueError("服务地址格式不正确，请检查协议、主机和端口。") from exc
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("服务地址应以 http:// 或 https:// 开头，例如 http://127.0.0.1:11434")
    if parts.query or parts.fragment:
        raise ValueError("服务地址中不要包含 ? 查询参数或 # 片段。")
    return url


@dataclass
class AppConfig:
    backend: str = "ollama"  # "ollama" or "openai" (OpenAI-compatible remote API)
    base_url: str = DEFAULT_BASE_URL
    model: str = ""
    remote_base_url: str = DEFAULT_REMOTE_BASE_URL
    remote_model: str = DEFAULT_REMOTE_MODEL
    target_language: str = AUTO
    hotkey: str = DEFAULT_HOTKEY
    max_source_chars: int = DEFAULT_MAX_SOURCE_CHARS
    # Geometry of the transparent screen-translation window. None = automatic.
    window_x: int | None = None
    window_y: int | None = None
    window_width: int = DEFAULT_WINDOW_WIDTH
    window_height: int = DEFAULT_WINDOW_HEIGHT


FIELD_NAMES = frozenset(f.name for f in fields(AppConfig))


def config_from_dict(raw: object) -> AppConfig:
    """Build a safe config from arbitrary decoded JSON."""
    cfg = AppConfig()
    if not isinstance(raw, dict):
        return cfg

    backend = raw.get("backend")
    if isinstance(backend, str) and backend in ("ollama", "openai"):
        cfg.backend = backend

    base_url = raw.get("base_url")
    if isinstance(base_url, str):
        try:
            cfg.base_url = normalize_base_url(base_url)
        except ValueError:
            logger.warning("Ignoring invalid base_url in saved config")

    model = raw.get("model")
    if isinstance(model, str):
        cfg.model = model.strip()[:200]

    remote_base = raw.get("remote_base_url")
    if isinstance(remote_base, str):
        try:
            cfg.remote_base_url = normalize_remote_base_url(remote_base)
        except ValueError:
            logger.warning("Ignoring invalid remote_base_url in saved config")
    remote_model = raw.get("remote_model")
    if isinstance(remote_model, str):
        cfg.remote_model = remote_model.strip()[:200]

    target = raw.get("target_language")
    if isinstance(target, str) and target in VALID_TARGET_CODES:
        cfg.target_language = target

    hotkey = raw.get("hotkey")
    if isinstance(hotkey, str):
        try:
            cfg.hotkey = parse_hotkey(hotkey).text
        except HotkeyError:
            logger.warning("Ignoring invalid hotkey in saved config")

    max_chars = raw.get("max_source_chars")
    if isinstance(max_chars, int) and not isinstance(max_chars, bool):
        cfg.max_source_chars = max(200, min(12000, max_chars))

    for axis, minimum, maximum in (
        ("window_width", MIN_WINDOW_WIDTH, 2200),
        ("window_height", MIN_WINDOW_HEIGHT, 1600),
    ):
        value = raw.get(axis)
        if isinstance(value, int) and not isinstance(value, bool):
            setattr(cfg, axis, max(minimum, min(maximum, value)))

    for axis in ("window_x", "window_y"):
        value = raw.get(axis)
        if isinstance(value, int) and not isinstance(value, bool):
            setattr(cfg, axis, value)
    return cfg


class ConfigStore:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else config_dir() / "config.json"

    def load(self) -> AppConfig:
        try:
            raw_text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return AppConfig()
        except OSError as exc:
            logger.warning("Cannot read config %s: %s", self.path, exc)
            return AppConfig()
        try:
            raw = json.loads(raw_text)
        except ValueError:
            logger.warning("Ignoring corrupt config file %s", self.path)
            return AppConfig()
        if not isinstance(raw, dict):
            return AppConfig()
        return config_from_dict(raw)

    def save(self, config: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(config), ensure_ascii=False, indent=2) + "\n"
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)
