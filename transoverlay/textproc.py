"""Small text helpers shared by the capture flow and the translation service."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"


def clean_captured_text(text: str | None) -> str:
    """Normalise text that was copied from another application."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = text.strip().strip("\ufeff\u200b").strip()
    return text


def strip_reasoning_stream(chunks: Iterable[str]) -> Iterator[str]:
    """Drop a leading ``<think>…</think>`` block from streamed model output.

    Older Ollama releases inline reasoning tags in ``message.content`` and
    ignore ``think: false``.  With this filter those tags never reach the
    overlay.  Normal text is passed through with its original whitespace.
    """
    buffer = ""
    in_think = False
    decided = False

    for chunk in chunks:
        if not chunk:
            continue
        buffer += chunk
        while True:
            if not decided:
                stripped = buffer.lstrip()
                if not stripped:
                    buffer = ""
                    break
                if stripped.startswith(_THINK_OPEN):
                    in_think = True
                    decided = True
                    buffer = stripped[len(_THINK_OPEN):]
                    continue
                if _THINK_OPEN.startswith(stripped):
                    break  # Could still become "<think>" on the next chunk.
                decided = True
                yield buffer
                buffer = ""
                break

            if in_think:
                index = buffer.find(_THINK_CLOSE)
                if index == -1:
                    # Keep just enough tail to match a closing tag split across chunks.
                    keep = len(_THINK_CLOSE) - 1
                    if len(buffer) > keep:
                        buffer = buffer[-keep:]
                    break
                buffer = buffer[index + len(_THINK_CLOSE):]
                in_think = False
                continue

            if buffer:
                yield buffer
                buffer = ""
            break

    if buffer and not in_think and (not decided or not _THINK_OPEN.startswith(buffer.lstrip())):
        yield buffer
