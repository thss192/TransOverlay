"""Well-known locations for configuration, logs and bundled assets."""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "TransOverlay"


def _base_dir(env_override: str, win_env: str, fallback: Path) -> Path:
    override = os.environ.get(env_override)
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get(win_env)
        if base:
            return Path(base) / APP_DIR_NAME
    return fallback


def config_dir() -> Path:
    """Directory containing config.json (override: TRANSOVERLAY_CONFIG_DIR)."""
    return _base_dir(
        "TRANSOVERLAY_CONFIG_DIR",
        "APPDATA",
        Path.home() / ".config" / APP_DIR_NAME,
    )


def log_dir() -> Path:
    """Directory containing the rotating log file (override: TRANSOVERLAY_LOG_DIR)."""
    return _base_dir(
        "TRANSOVERLAY_LOG_DIR",
        "LOCALAPPDATA",
        Path.home() / ".local" / "state" / APP_DIR_NAME,
    ) / "logs"


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def asset_path(name: str) -> Path:
    return package_dir() / "assets" / name
