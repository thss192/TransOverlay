"""Screen-text OCR: RapidOCR wrapper and paragraph grouping.

OCR runs on a downscaled copy of the captured screen region.  Bounding boxes
are returned normalised to 0..1 so they can be painted back at any window size
and DPI.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from itertools import pairwise

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

logger = logging.getLogger(__name__)

MAX_OCR_WIDTH = 1400
OCR_PADDING = 32
# Normal-sized overlay regions (a 620x380 default at 150% DPI becomes ~576px
# tall after capture) are recognised in one pass.  Only genuinely tall crops
# are split into tiles; splitting a 576px crop made short lines less reliable.
TILE_TRIGGER_HEIGHT = 800
TILE_HEIGHT = 380
TILE_OVERLAP = 50
MIN_CONFIDENCE = 0.4
LINE_GAP_FACTOR = 0.8
HORIZONTAL_OVERLAP_RATIO = 0.35
_NEW_UNIT_RE = re.compile(
    r"^\s*(?:[•●▪◦·∙‣–—*]\s*|-\s+|\d+(?:\.\d+)*[\.、)]\s*(?=[A-Za-z\u4e00-\u9fff])|[A-Za-z][\.\)]\s+)"
)
_NUMBERED_HEADING_RE = re.compile(
    r"^\s*\d+(?:\.\d+)*[\.、)]\s*(?=[A-Za-z\u4e00-\u9fff])"
)
_TERMINAL_RE = re.compile(r"[\.!?。！？:：]\s*$")
_ROW_FRAGMENT_RE = re.compile(
    r"^\s*[\[\(（]?\s*[0-9一二三四五六七八九十]+\s*[\]\)）]?[.,，。;；、]*\s*$"
)


@dataclass(frozen=True)
class OcrLine:
    text: str
    rect: tuple[float, float, float, float]  # left, top, width, height (normalised)
    confidence: float = 0.0


@dataclass(frozen=True)
class OcrBlock:
    text: str
    rect: tuple[float, float, float, float]
    confidence: float = 0.0
    # Bounding boxes of the individual OCR lines that make up this block.
    # The renderer uses their heights to reproduce the original font size and
    # line layout on screen.
    line_rects: tuple[tuple[float, float, float, float], ...] = ()
    # Text of each OCR line, in the same order as ``line_rects``.
    line_texts: tuple[str, ...] = ()


class OcrError(Exception):
    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(f"{message} {hint}".strip())
        self.message = message
        self.hint = hint


def _clamp_rect(rect: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x, y, w, h = rect
    x = max(0.0, min(1.0, float(x)))
    y = max(0.0, min(1.0, float(y)))
    w = max(0.0, min(1.0 - x, float(w)))
    h = max(0.0, min(1.0 - y, float(h)))
    # Rounding keeps repeated OCR cycles stable against float noise such as
    # 0.1 + 0.1 - 0.1 becoming 0.09999999999999998.
    return (round(x, 6), round(y, 6), round(w, 6), round(h, 6))


def group_lines_into_blocks(lines: list[OcrLine]) -> list[OcrBlock]:
    """Merge OCR lines into paragraph-like blocks using geometry only.

    A line joins a block above it when it is close enough vertically and
    overlaps horizontally.  That keeps two-column layouts in separate blocks
    while joining the wrapped lines of a normal paragraph.
    """
    cleaned: list[OcrLine] = []
    for line in lines:
        text = (line.text or "").strip()
        if not text or line.confidence < MIN_CONFIDENCE:
            continue
        x, y, w, h = _clamp_rect(line.rect)
        if w <= 0.001 or h <= 0.001:
            continue
        cleaned.append(OcrLine(text=text, rect=(x, y, w, h), confidence=float(line.confidence)))

    # Top-to-bottom, left-to-right.  (Sorting by row index computed from each
    # line's own height reorders tightly packed lines when their OCR heights
    # vary by a few pixels, which used to split one paragraph into fragments.)
    cleaned.sort(key=lambda item: (item.rect[1], item.rect[0]))
    cleaned = _merge_row_fragments(cleaned)
    cleaned.sort(key=lambda item: (item.rect[1], item.rect[0]))

    groups: list[dict] = []
    for line in cleaned:
        x, y, w, h = line.rect
        x2, y2 = x + w, y + h
        best_index = -1
        best_gap = float("inf")
        for index, group in enumerate(groups):
            if _starts_new_block(line, group["lines"][-1]):
                continue
            gx, gy, gx2, gy2 = group["rect"]
            gap = y - gy2
            if gap < -0.35 * h or gap > LINE_GAP_FACTOR * h:
                continue
            overlap = min(x2, gx2) - max(x, gx)
            ratio = max(0.0, overlap) / max(1e-6, min(w, gx2 - gx))
            if ratio < HORIZONTAL_OVERLAP_RATIO:
                continue
            if gap < best_gap:
                best_gap = gap
                best_index = index
        if best_index == -1:
            groups.append({"lines": [line], "rect": (x, y, x2, y2)})
        else:
            group = groups[best_index]
            group["lines"].append(line)
            gx, gy, gx2, gy2 = group["rect"]
            group["rect"] = (min(gx, x), min(gy, y), max(gx2, x2), max(gy2, y2))

    blocks: list[OcrBlock] = []
    for group in groups:
        members: list[OcrLine] = group["lines"]
        gx, gy, gx2, gy2 = group["rect"]
        total_weight = sum(max(0.01, member.confidence) for member in members)
        confidence = sum(member.confidence * max(0.01, member.confidence) for member in members) / total_weight
        blocks.append(
            OcrBlock(
                text="\n".join(member.text for member in members),
                rect=_clamp_rect((gx, gy, gx2 - gx, gy2 - gy)),
                confidence=confidence,
                line_rects=tuple(member.rect for member in members),
                line_texts=tuple(member.text for member in members),
            )
        )
    blocks.sort(key=lambda block: (block.rect[1], block.rect[0]))
    return blocks


def _qimage_to_bgr(image: QImage):
    """Copy a QImage into a contiguous HxWx3 BGR numpy array."""
    import numpy as np

    converted = image.convertToFormat(QImage.Format.Format_RGB888)
    width, height = converted.width(), converted.height()
    stride = converted.bytesPerLine()
    raw = np.frombuffer(converted.constBits(), dtype=np.uint8, count=stride * height)
    rgb = raw.reshape(height, stride)[:, : width * 3].reshape(height, width, 3)
    return np.ascontiguousarray(rgb[:, :, ::-1])


def _tile_bands(
    height: int, tile_height: int = TILE_HEIGHT, overlap: int = TILE_OVERLAP
) -> list[tuple[int, int]]:
    """Overlapping horizontal bands for dense, tall screen crops."""
    bands: list[tuple[int, int]] = []
    y = 0
    while y + tile_height < height:
        bands.append((y, y + tile_height))
        y += tile_height - overlap
    bands.append((max(0, height - tile_height), height))
    return bands


def _merge_ocr_entries(entries: list[dict]) -> list[dict]:
    """Merge duplicate boxes from overlapping OCR passes.

    The same visual line can be found by two passes with slightly different
    boxes.  When one box is only a small fragment inside a wider line (for
    example an isolated citation at the end of a sentence), keep the wider
    complete line.  Otherwise prefer the more confident reading, with text
    length as the tie-breaker.
    """
    entries.sort(key=lambda entry: ((entry["y0"] + entry["y1"]) / 2.0, entry["x0"]))
    kept: list[dict] = []
    for entry in entries:
        cy = (entry["y0"] + entry["y1"]) / 2.0
        entry_h = max(1.0, entry["y1"] - entry["y0"])
        entry_w = max(1.0, entry["x1"] - entry["x0"])
        duplicate = False
        for index in range(len(kept) - 1, -1, -1):
            other = kept[index]
            other_cy = (other["y0"] + other["y1"]) / 2.0
            other_h = max(1.0, other["y1"] - other["y0"])
            other_w = max(1.0, other["x1"] - other["x0"])
            if abs(cy - other_cy) > 0.35 * min(entry_h, other_h):
                continue
            overlap = min(entry["x1"], other["x1"]) - max(entry["x0"], other["x0"])
            if overlap <= 0.35 * min(entry_w, other_w):
                continue
            duplicate = True
            if min(entry_w, other_w) < 0.55 * max(entry_w, other_w):
                winner = entry if entry_w > other_w else other
            else:
                if abs(entry["conf"] - other["conf"]) <= 0.03:
                    # Same reading overall confidence: the longer text often
                    # keeps a leading bullet glyph or punctuation the other
                    # pass dropped.
                    entry_key = (len(entry["text"]), entry["conf"])
                    other_key = (len(other["text"]), other["conf"])
                else:
                    entry_key = (entry["conf"], len(entry["text"]))
                    other_key = (other["conf"], len(other["text"]))
                winner = entry if entry_key > other_key else other
            kept[index] = winner
            break
        if not duplicate:
            kept.append(entry)
    kept.sort(key=lambda entry: (entry["y0"], entry["x0"]))
    return kept


def _merge_row_fragments(lines: list[OcrLine]) -> list[OcrLine]:
    """Attach tiny same-row citation fragments back to their sentence line."""
    ordered = sorted(lines, key=lambda line: (line.rect[1] + line.rect[3] / 2.0, line.rect[0]))
    used: set[int] = set()
    merged: list[OcrLine] = []
    for index, line in enumerate(ordered):
        if index in used:
            continue
        text = line.text
        x, y, width, height = line.rect
        right = x + width
        confidence = line.confidence
        for other_index in range(index + 1, len(ordered)):
            if other_index in used:
                continue
            other = ordered[other_index]
            ox, oy, ow, oh = other.rect
            if abs((oy + oh / 2.0) - (y + height / 2.0)) > 0.35 * min(height, oh):
                continue
            gap = ox - right
            if gap > 0.04:
                break
            if gap < -0.01 or not _ROW_FRAGMENT_RE.match(other.text):
                continue
            used.add(other_index)
            text = f"{text} {other.text.strip()}".strip()
            new_right = max(right, ox + ow)
            right = new_right
            width = new_right - x
            height = max(y + height, oy + oh) - y
            confidence = max(confidence, other.confidence)
        merged.append(OcrLine(text=text, rect=(x, y, width, height), confidence=confidence))
    return merged


def _starts_new_block(line: OcrLine, previous_line: OcrLine) -> bool:
    """Detect bullets, numbered items and terminal-punctuation/indent breaks."""
    if _NEW_UNIT_RE.match(line.text):
        return True
    # A short numbered heading ("1.1. Dimensions of Composability") is often
    # immediately followed by its paragraph with almost no vertical gap, and
    # OCR frequently drops the space after "1.1.".  Do not let the paragraph's
    # first line join the heading just because the previous line lacks a final
    # period.  Only do this when the numbered line is much shorter than the
    # following line, so a wrapped numbered list item stays one unit.
    if (
        _NUMBERED_HEADING_RE.match(previous_line.text)
        and previous_line.rect[2] < 0.6 * line.rect[2]
    ):
        return True
    return bool(
        _TERMINAL_RE.search(previous_line.text)
        and abs(line.rect[0] - previous_line.rect[0]) > 0.012
    )


def _has_suspicious_gap(entries: list[dict], image_height: int) -> bool:
    """A big gap after an incomplete full-width line suggests a skipped line."""
    if len(entries) < 3:
        return False
    heights = sorted(max(1.0, entry["y1"] - entry["y0"]) for entry in entries)
    median_height = heights[len(heights) // 2]
    max_width = max(max(1.0, entry["x1"] - entry["x0"]) for entry in entries)
    ordered = sorted(entries, key=lambda entry: (entry["y0"] + entry["y1"]) / 2.0)
    for previous, following in pairwise(ordered):
        previous_h = previous["y1"] - previous["y0"]
        following_h = following["y1"] - following["y0"]
        if min(previous_h, following_h) < 0.6 * median_height:
            # Ignore tiny page numbers/footnote markers next to a heading gap.
            continue
        previous_w = previous["x1"] - previous["x0"]
        following_w = following["x1"] - following["x0"]
        if previous_w < 0.55 * max_width:
            # A short line (heading, last line of a paragraph) is expected to
            # be followed by a real paragraph gap.
            continue
        if _TERMINAL_RE.search(previous["text"].strip()):
            # A completed sentence can legitimately be followed by paragraph
            # spacing; commas/semicolons/mid-sentence words cannot.
            continue
        overlap = min(previous["x1"], following["x1"]) - max(previous["x0"], following["x0"])
        if overlap <= 0.35 * max(1.0, min(previous_w, following_w)):
            continue
        gap = following["y0"] - previous["y1"]
        if gap > max(0.008 * image_height, 0.5 * median_height):
            return True
    return False


class RapidOcrEngine:
    """Lazy wrapper around ``rapidocr_onnxruntime`` (CPU, fully local)."""

    def __init__(self, max_width: int = MAX_OCR_WIDTH) -> None:
        self._engine = None
        self._max_width = max_width

    def _ensure_engine(self):
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:  # ImportError or a broken native dependency
            raise OcrError(
                "OCR 引擎不可用",
                "请重新安装依赖：pip install -r requirements.txt；打包版请使用完整的发行包。",
            ) from exc
        try:
            started = time.perf_counter()
            self._engine = RapidOCR()
            logger.info("RapidOCR initialised in %.2fs", time.perf_counter() - started)
        except Exception as exc:
            raise OcrError(
                "OCR 引擎初始化失败",
                "请检查网络盘/杀毒软件是否拦截了 models 目录，或重新安装依赖后重试。",
            ) from exc
        return self._engine

    def recognize(self, image: QImage, progress=None) -> list[OcrLine]:
        if image is None or image.isNull():
            return []
        engine = self._ensure_engine()
        working = image
        if working.width() > self._max_width:
            working = working.scaledToWidth(
                self._max_width, Qt.TransformationMode.SmoothTransformation
            )
        width, height = float(working.width()), float(working.height())
        tiled = working.height() > TILE_TRIGGER_HEIGHT
        bands = _tile_bands(working.height()) if tiled else [(0, working.height())]

        def notify(text: str) -> None:
            if progress is not None:
                try:
                    progress(text)
                except Exception:
                    logger.debug("OCR progress callback failed", exc_info=True)

        try:
            import numpy as np

            bgr = _qimage_to_bgr(working)

            def collect(use_bands: list[tuple[int, int]], cut_guard: bool) -> list[dict]:
                raw: list[dict] = []
                for band_top, band_bottom in use_bands:
                    # RapidOCR's detector/recogniser is noticeably less reliable
                    # on some text lines when they touch the captured crop's
                    # edges or the input has certain aspect ratios.  A
                    # replicate-padded border made recognition stable in live
                    # desktop tests.
                    padded = np.pad(
                        bgr[band_top:band_bottom],
                        ((OCR_PADDING, OCR_PADDING), (OCR_PADDING, OCR_PADDING), (0, 0)),
                        mode="edge",
                    )
                    result, _elapsed = engine(padded)
                    band_height = band_bottom - band_top
                    for item in result or []:
                        try:
                            box, text, score = item[0], item[1], item[2]
                            xs = [float(point[0]) - OCR_PADDING for point in box]
                            ys = [float(point[1]) - OCR_PADDING for point in box]
                        except (TypeError, ValueError, IndexError):
                            logger.debug("Skipping malformed RapidOCR result item", exc_info=True)
                            continue
                        text = str(text).strip()
                        if not text:
                            continue
                        x0, x1 = min(xs), max(xs)
                        y0, y1 = min(ys), max(ys)
                        if cut_guard and (y0 <= 1 or y1 >= band_height - 1):
                            # Cut by a tile boundary: the overlapping band
                            # contains the complete version of this line.
                            continue
                        raw.append(
                            {
                                "text": text,
                                "x0": x0,
                                "x1": x1,
                                "y0": y0 + band_top,
                                "y1": y1 + band_top,
                                "conf": float(score),
                            }
                        )
                return _merge_ocr_entries(raw)

            notify("正在识别文字 · 第 1 遍…")
            kept = collect(bands, tiled)
            # OCR occasionally skips a dense line in a tight paragraph, and
            # different segmentation strategies miss *different* lines.  Keep
            # retrying with alternate strategies while a suspicious gap
            # remains: (1) the other basic segmentation, (2) a smaller tile
            # with a larger overlap to move all tile boundaries.
            if tiled:
                alternatives = [
                    ([(0, working.height())], False),
                    (_tile_bands(working.height(), 300, 80), True),
                ]
            else:
                alternatives = [
                    (_tile_bands(working.height()), True),
                    (_tile_bands(working.height(), 300, 80), True),
                ]
            for alternate_index, (alternate_bands, alternate_cut_guard) in enumerate(alternatives, start=2):
                if not _has_suspicious_gap(kept, working.height()):
                    break
                logger.info("OCR line gap detected; retrying with alternate segmentation")
                notify(f"正在识别文字 · 补读第 {alternate_index} 遍…")
                alternate = collect(alternate_bands, alternate_cut_guard)
                kept = _merge_ocr_entries(kept + alternate)
        except OcrError:
            raise
        except Exception as exc:
            logger.exception("RapidOCR failed")
            raise OcrError(
                "屏幕文字识别失败",
                "请缩小悬浮窗区域后重试，或查看日志了解详情。",
            ) from exc

        kept.sort(key=lambda r: (r["y0"], r["x0"]))
        lines: list[OcrLine] = []
        for entry in kept:
            rect = (
                entry["x0"] / width,
                entry["y0"] / height,
                (entry["x1"] - entry["x0"]) / width,
                (entry["y1"] - entry["y0"]) / height,
            )
            lines.append(
                OcrLine(text=entry["text"], rect=_clamp_rect(rect), confidence=entry["conf"])
            )
        return lines
