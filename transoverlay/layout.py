"""Line-slot layout for in-place translations.

The OCR/grouping stage produces paragraphs made of visual text lines.  A
paragraph is translated as one coherent unit, but it is laid out again as a
sequence of independent line slots: every original line gets its own small
opaque background and at most one line of translated text.  No paragraph-wide
background is ever merged across lines.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtGui import QFont, QFontMetricsF, QTextLayout, QTextOption

ORIGINAL_FONT_FACTOR = 0.88
FONT_WIDTH_CALIBRATION = 0.95
MIN_RENDER_FONT_PX = 8
SLOT_PADDING_X = 2.0
_NATURAL_BREAK_AFTER = frozenset("，。；：、！？,.;:!?…）”’》】」』")


@dataclass(frozen=True)
class RenderSlot:
    """One source line slot and the piece of translation rendered inside it."""

    slot_id: int
    rect: tuple[float, float, float, float]  # normalised source line rectangle
    text: str
    font_px: int
    centered: bool = False
    overflow: bool = False


@dataclass(frozen=True)
class SlotLayout:
    slots: tuple[RenderSlot, ...]
    font_px: int
    shrunk: bool = False
    overflow: bool = False


def _contains_cjk(text: str) -> bool:
    for char in text:
        cp = ord(char)
        if (
            0x3040 <= cp <= 0x30FF
            or 0x3400 <= cp <= 0x4DBF
            or 0x4E00 <= cp <= 0x9FFF
            or 0xAC00 <= cp <= 0xD7AF
            or 0xF900 <= cp <= 0xFAFF
        ):
            return True
    return False


@lru_cache(maxsize=256)
def _reference_advance_at_100(text: str, cjk: bool) -> float:
    font = QFont("Microsoft YaHei UI" if cjk else "Segoe UI")
    font.setPixelSize(100)
    return QFontMetricsF(font).horizontalAdvance(text)


@lru_cache(maxsize=64)
def slot_font(pixel_size: int) -> QFont:
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(max(1, int(pixel_size)))
    font.setWeight(QFont.Weight.Medium)
    return font


def estimate_font_px(
    text: str,
    line_rects: tuple[tuple[float, float, float, float], ...],
    canvas_width: float,
    canvas_height: float,
) -> int:
    """Estimate the original nominal font size for one OCR paragraph."""
    rects = [rect for rect in line_rects if rect[2] > 0 and rect[3] > 0]
    fallback_heights = sorted(rect[3] * canvas_height for rect in rects)
    fallback = (
        max(MIN_RENDER_FONT_PX, round(fallback_heights[len(fallback_heights) // 2] * ORIGINAL_FONT_FACTOR))
        if fallback_heights
        else 14
    )
    if not rects:
        return fallback
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    estimates: list[float] = []
    for line_text, rect in zip(lines, rects):
        box_width = rect[2] * canvas_width
        if box_width < 4 or not line_text:
            continue
        advance = _reference_advance_at_100(line_text, _contains_cjk(line_text))
        if advance <= 1:
            continue
        estimates.append(box_width * 100.0 / advance * FONT_WIDTH_CALIBRATION)
    if not estimates:
        return fallback
    estimates.sort()
    median = estimates[len(estimates) // 2]
    return max(MIN_RENDER_FONT_PX, round(median))


def centered_block_ids(blocks: Sequence[object]) -> set[int]:
    """Detect centre-aligned headings/authors from actual OCR line geometry.

    A wrapped centred block has lines with different left edges but a common
    horizontal centre; a left-aligned body paragraph has a common left edge
    and varying centres.  Single-line headings are recognised by sitting near
    the centre of the body text column (not the centre of the overlay window:
    the window is often wider than the page or not perfectly centred on it).
    """
    if not blocks:
        return set()
    block_lines = {
        block.block_id: tuple(getattr(block, "line_rects", ()) or (block.rect,))
        for block in blocks
    }
    wide_multiline = [
        block
        for block in blocks
        if len(block_lines[block.block_id]) >= 2 and block.rect[2] > 0
    ]
    has_column = False
    col_left = col_right = col_centre = col_width = 0.0
    if wide_multiline:
        max_width = max(block.rect[2] for block in wide_multiline)
        body_blocks = [block for block in wide_multiline if block.rect[2] >= 0.6 * max_width]
        body_lines = [rect for block in body_blocks for rect in block_lines[block.block_id]]
        col_left = min(rect[0] for rect in body_lines)
        col_right = max(rect[0] + rect[2] for rect in body_lines)
        col_width = col_right - col_left
        if col_width > 0.05:
            has_column = True
            col_centre = (col_left + col_right) / 2.0

    result: set[int] = set()
    for block in blocks:
        rects = block_lines[block.block_id]
        block_centre = block.rect[0] + block.rect[2] / 2.0
        if len(rects) >= 2:
            lefts = [rect[0] for rect in rects]
            centres = [rect[0] + rect[2] / 2.0 for rect in rects]
            left_spread = max(lefts) - min(lefts)
            centre_spread = max(centres) - min(centres)
            if centre_spread <= 0.015 and centre_spread + 0.002 < left_spread:
                result.add(block.block_id)
                continue
            # Authors / affiliations can be two centred lines with nearly equal
            # widths, so line-edge variance alone cannot tell.  A narrower
            # block whose centre matches the body column is centred.
            if (
                has_column
                and block.rect[2] < 0.9 * col_width
                and abs(block_centre - col_centre) <= 0.03
            ):
                result.add(block.block_id)
            continue
        if has_column:
            if abs(block_centre - col_centre) > 0.025 or block.rect[2] > 1.15 * col_width:
                continue
            # A single full-width body line starting at the column's left edge
            # is left-aligned; a title is inset and centred.
            if abs(block.rect[0] - col_left) <= 0.008 and block.rect[2] >= 0.85 * col_width:
                continue
            result.add(block.block_id)
        elif block.rect[2] < 0.90 and abs(block_centre - 0.5) <= 0.02:
            result.add(block.block_id)
    return result


def _normalise_translation(text: str) -> str:
    return " ".join((text or "").split())


def _flow_once(
    remaining: str,
    rects: Sequence[tuple[float, float, float, float]],
    font: QFont,
    canvas_width: float,
    canvas_height: float,
    *,
    max_line_width: float | None = None,
    prefer_natural: bool = False,
) -> tuple[list[str], str]:
    """Put the longest fitting prefix of ``remaining`` into each slot."""
    chunks: list[str] = []
    for _x, _y, width, _height in rects:
        if not remaining:
            chunks.append("")
            continue
        line_width = max(1.0, width * canvas_width - 2.0 * SLOT_PADDING_X)
        if max_line_width is not None:
            line_width = min(line_width, max_line_width)
        layout = QTextLayout(remaining, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        line = layout.createLine()
        if not line.isValid():
            layout.endLayout()
            chunks.append("")
            continue
        line.setLineWidth(line_width)
        start = line.textStart()
        length = line.textLength()
        layout.endLayout()
        if length <= 0:
            chunks.append("")
            continue
        original = remaining[start : start + length]
        rest = remaining[start + length :]
        cut = 0
        if prefer_natural:
            trimmed = original.rstrip()
            floor = max(1, int(len(trimmed) * 0.55))
            for position in range(len(trimmed) - 1, floor - 1, -1):
                if trimmed[position] in _NATURAL_BREAK_AFTER:
                    cut = position + 1
                    break
        if cut and cut < len(original):
            chunk = original[:cut].rstrip()
            remaining = (original[cut:] + rest).lstrip()
        else:
            chunk = original.rstrip()
            remaining = rest.lstrip()
        chunks.append(chunk)
    return chunks, remaining


def _balanced_chunks(
    text: str,
    rects: Sequence[tuple[float, float, float, float]],
    font: QFont,
    canvas_width: float,
    canvas_height: float,
) -> list[str] | None:
    """Spread a short translation over the original line slots.

    Greedy filling puts as much text as possible in the first slots and leaves
    trailing source lines as empty black bars.  When the translation can fit
    into all source line slots at the same font size, find the narrowest line
    width that still fits; that balances the lines across every original slot.
    Very short translations are left greedy so we do not create one-character
    lines.
    """
    widths = [max(1.0, rect[2] * canvas_width - 2.0 * SLOT_PADDING_X) for rect in rects]
    max_width = max(widths)
    low = max(60.0, max_width * 0.15)
    if low >= max_width:
        return None
    _chunks, low_remaining = _flow_once(
        text, rects, font, canvas_width, canvas_height,
        max_line_width=low, prefer_natural=True,
    )
    if not low_remaining:
        return None  # even a very narrow line fits; keep the normal greedy flow
    _chunks, high_remaining = _flow_once(
        text, rects, font, canvas_width, canvas_height,
        max_line_width=max_width, prefer_natural=True,
    )
    if high_remaining:
        return None
    lo, hi = low, max_width
    for _ in range(14):
        mid = (lo + hi) / 2.0
        _chunks, remaining = _flow_once(
            text, rects, font, canvas_width, canvas_height,
            max_line_width=mid, prefer_natural=True,
        )
        if remaining:
            lo = mid
        else:
            hi = mid
    chunks, remaining = _flow_once(
        text, rects, font, canvas_width, canvas_height,
        max_line_width=hi, prefer_natural=True,
    )
    if remaining:
        return None
    return chunks


def layout_translation_in_slots(
    translation: str,
    line_rects: Sequence[tuple[float, float, float, float]],
    *,
    font_px: int,
    centered: bool,
    canvas_width: float,
    canvas_height: float,
) -> SlotLayout:
    """Translate returns one string; place it separately into the source line slots.

    Every source line slot is returned, even when there is no translation text
    left for it: painting an opaque empty slot is required to hide that
    original line.  The same font size is used for the whole translation unit
    where possible, and only reduced when the complete text would not fit.
    """
    rects = [tuple(float(value) for value in rect) for rect in line_rects]
    rects = [rect for rect in rects if rect[2] > 0 and rect[3] > 0]
    if not rects:
        return SlotLayout((), int(font_px))
    start_size = max(MIN_RENDER_FONT_PX, int(font_px))
    text = _normalise_translation(translation)
    if not text:
        return SlotLayout(
            tuple(
                RenderSlot(index, rect, "", start_size, centered)
                for index, rect in enumerate(rects)
            ),
            start_size,
        )

    chosen_size = MIN_RENDER_FONT_PX
    chunks: list[str] = []
    remaining = text
    for size in range(start_size, MIN_RENDER_FONT_PX - 1, -1):
        attempt_chunks, attempt_remaining = _flow_once(
            text, rects, slot_font(size), canvas_width, canvas_height
        )
        if not attempt_remaining:
            chosen_size = size
            chunks = attempt_chunks
            remaining = ""
            break
        if size == MIN_RENDER_FONT_PX:
            chosen_size = size
            chunks = attempt_chunks
            remaining = attempt_remaining

    if not remaining and len(rects) > 1:
        balanced = _balanced_chunks(
            text, rects, slot_font(chosen_size), canvas_width, canvas_height
        )
        if balanced is not None:
            chunks = balanced

    rendered = [
        RenderSlot(index, rect, chunk, chosen_size, centered)
        for index, (rect, chunk) in enumerate(zip(rects, chunks))
    ]

    # If even the minimum readable size is not enough, add line slots directly
    # below the last original line instead of dropping or clipping text.
    overflow = False
    if remaining:
        overflow = True
        last_x, last_y, last_w, last_h = rects[-1]
        gap = max(0.001, last_h * 0.05)
        next_y = last_y + last_h + gap
        next_id = len(rects)
        for _ in range(128):
            if not remaining:
                break
            extra_rect = (last_x, next_y, last_w, last_h)
            more, next_remaining = _flow_once(
                remaining, (extra_rect,), slot_font(chosen_size), canvas_width, canvas_height
            )
            chunk = more[0] if more else ""
            if not chunk:
                chunk = remaining
                next_remaining = ""
            rendered.append(
                RenderSlot(next_id, extra_rect, chunk, chosen_size, centered, overflow=True)
            )
            next_id += 1
            next_y += last_h + gap
            remaining = next_remaining
        if remaining:
            # Extremely long output: keep every character in the final slot.
            rendered[-1] = RenderSlot(
                rendered[-1].slot_id,
                rendered[-1].rect,
                rendered[-1].text + remaining,
                chosen_size,
                centered,
                overflow=True,
            )

    return SlotLayout(tuple(rendered), chosen_size, shrunk=chosen_size < start_size, overflow=overflow)
