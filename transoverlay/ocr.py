"""Screen-text OCR: RapidOCR wrapper and paragraph grouping.

OCR runs on a downscaled copy of the captured screen region.  Bounding boxes
are returned normalised to 0..1 so they can be painted back at any window size
and DPI.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

logger = logging.getLogger(__name__)

MAX_OCR_WIDTH = 1400
OCR_PADDING = 32
MIN_CONFIDENCE = 0.4
LINE_GAP_FACTOR = 0.8
HORIZONTAL_OVERLAP_RATIO = 0.35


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

    cleaned.sort(key=lambda item: (round(item.rect[1] / max(item.rect[3], 0.002)), item.rect[0]))

    groups: list[dict] = []
    for line in cleaned:
        x, y, w, h = line.rect
        x2, y2 = x + w, y + h
        best_index = -1
        best_gap = float("inf")
        for index, group in enumerate(groups):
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

    def recognize(self, image: QImage) -> list[OcrLine]:
        if image is None or image.isNull():
            return []
        engine = self._ensure_engine()
        working = image
        if working.width() > self._max_width:
            working = working.scaledToWidth(
                self._max_width, Qt.TransformationMode.SmoothTransformation
            )
        try:
            import numpy as np

            bgr = _qimage_to_bgr(working)
            # RapidOCR's detector/recogniser is noticeably less reliable on
            # some text lines when they touch the captured crop's edges or the
            # input has certain aspect ratios.  A replicate-padded border made
            # recognition stable in our live desktop tests.
            padded = np.pad(
                bgr,
                ((OCR_PADDING, OCR_PADDING), (OCR_PADDING, OCR_PADDING), (0, 0)),
                mode="edge",
            )
            result, _elapsed = engine(padded)
        except OcrError:
            raise
        except Exception as exc:
            logger.exception("RapidOCR failed")
            raise OcrError(
                "屏幕文字识别失败",
                "请缩小悬浮窗区域后重试，或查看日志了解详情。",
            ) from exc
        if not result:
            return []
        lines: list[OcrLine] = []
        width, height = float(working.width()), float(working.height())
        for item in result:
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
            rect = (x0 / width, y0 / height, (x1 - x0) / width, (y1 - y0) / height)
            lines.append(OcrLine(text=text, rect=_clamp_rect(rect), confidence=float(score)))
        return lines
