"""Detection and best-effort startup of the local Ollama installation."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)
OLLAMA_DOWNLOAD_URL = "https://ollama.com/download/windows"


def find_ollama_executable() -> Path | None:
    found = shutil.which("ollama")
    if found:
        candidate = Path(found)
        if candidate.exists():
            return candidate
    candidates: list[Path] = []
    for env_name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_name)
        if base:
            candidates.append(Path(base) / "Programs" / "Ollama" / "ollama.exe")
            candidates.append(Path(base) / "Ollama" / "ollama.exe")
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    return None


def start_ollama_service(executable: Path | None = None) -> bool:
    """Start the installed Ollama tray app or ``ollama serve`` in the background."""
    exe = executable or find_ollama_executable()
    if exe is None or not exe.exists():
        return False
    app_exe = exe.with_name("ollama app.exe")
    args = [str(app_exe)] if app_exe.exists() else [str(exe), "serve"]
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    if not app_exe.exists():
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.Popen(
            args,
            cwd=str(exe.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            close_fds=True,
        )
        return True
    except OSError as exc:
        logger.warning("Could not start Ollama: %s", exc)
        return False
