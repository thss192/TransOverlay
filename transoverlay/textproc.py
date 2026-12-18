"""Small text helpers used by the translation service."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

_THINK_OPEN = "<think>"
_THINK_CLOSE = "</think>"
_BULLET_RE = re.compile(r"^\s*([•●▪◦·∙‣])\s*")


def has_translatable_text(text: str) -> bool:
    """Whether OCR found actual words rather than only numbers/punctuation."""
    return any(char.isalpha() for char in text)


def prepare_translation_source(lines: Iterable[str]) -> str:
    """Join OCR visual lines into one clean paragraph/list-item for the LLM.

    - Repairs words hyphenated only because of a line wrap (``dimen-`` +
      ``sions`` -> ``dimensions``).
    - Joins wrapped lines with a single space instead of forwarding hard line
      breaks that confuse local models.
    - Normalises OCR bullet glyphs to ``•`` and keeps one paragraph/unit clean.
    """
    parts: list[str] = []
    for raw in lines:
        line = " ".join(str(raw).split())
        if not line:
            continue
        line = _BULLET_RE.sub("• ", line)
        if not parts:
            parts.append(line)
            continue
        previous = parts[-1].rstrip()
        following = line.lstrip()
        if (
            previous.endswith("-")
            and len(previous) >= 2
            and previous[-2].isalpha()
            and following
            and following[0].islower()
        ):
            parts[-1] = previous[:-1] + following
        else:
            parts[-1] = previous + " " + following
    return " ".join(part.strip() for part in parts if part.strip())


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
