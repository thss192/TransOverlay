"""Well-known locations for configuration, logs and bundled assets."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

APP_DIR_NAME = "TransOverlay"


def _is_writable_dir(path: Path) -> bool:
    """Create ``path`` and prove we can write a file there."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".write_test_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def _first_writable_dir(candidates: list[Path]) -> Path:
    for candidate in candidates:
        if _is_writable_dir(candidate):
            return candidate
    # No candidate worked. Return the first so the caller's normal error path
    # still explains the preferred location to the user.
    return candidates[0]


def _portable_data_dir() -> Path | None:
    """Writable data directory next to a frozen exe (used only as a fallback).

    Versioned release folders share one ``TransOverlay-data`` folder in their
    parent, so settings survive replacing ``TransOverlay-0.7.1`` with a newer
    release folder next to it.
    """
    if not getattr(sys, "frozen", False):
        return None
    try:
        exe_dir = Path(sys.executable).resolve().parent
        if exe_dir.name.lower().startswith("transoverlay-"):
            return exe_dir.parent / "TransOverlay-data"
        return exe_dir / "TransOverlay-data"
    except OSError:
        return None


def config_dir() -> Path:
    """Directory containing config.json (override: TRANSOVERLAY_CONFIG_DIR).

    A low-integrity/sandboxed process may be denied writes to APPDATA and
    LOCALAPPDATA even though the ACL looks permissive.  Try the standard
    locations, then a folder next to the frozen exe and the per-user TEMP
    directory, so changing settings still succeeds and persists for that copy.
    """
    override = os.environ.get("TRANSOVERLAY_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    home = Path.home()
    candidates: list[Path] = []
    if os.name == "nt":
        if os.environ.get("APPDATA"):
            candidates.append(Path(os.environ["APPDATA"]) / APP_DIR_NAME)
        if os.environ.get("LOCALAPPDATA"):
            candidates.append(Path(os.environ["LOCALAPPDATA"]) / APP_DIR_NAME)
    portable = _portable_data_dir()
    if portable is not None:
        candidates.append(portable)
    candidates.append(Path(tempfile.gettempdir()) / APP_DIR_NAME)
    candidates.append(home / ".config" / APP_DIR_NAME)
    return _first_writable_dir(candidates)


def log_dir() -> Path:
    """Directory containing the rotating log file (override: TRANSOVERLAY_LOG_DIR)."""
    override = os.environ.get("TRANSOVERLAY_LOG_DIR")
    if override:
        return Path(override).expanduser()
    home = Path.home()
    candidates: list[Path] = []
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        candidates.append(Path(os.environ["LOCALAPPDATA"]) / APP_DIR_NAME / "logs")
    portable = _portable_data_dir()
    if portable is not None:
        candidates.append(portable / "logs")
    candidates.append(Path(tempfile.gettempdir()) / APP_DIR_NAME / "logs")
    candidates.append(home / ".local" / "state" / APP_DIR_NAME / "logs")
    return _first_writable_dir(candidates)


def package_dir() -> Path:
    return Path(__file__).resolve().parent


def asset_path(name: str) -> Path:
    return package_dir() / "assets" / name
