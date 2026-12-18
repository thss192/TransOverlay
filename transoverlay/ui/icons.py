"""Vector icons drawn at runtime, plus the bundled application icon."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from ..paths import asset_path


def _draw_icon(name: str, color: str, size: int) -> QPixmap:
    scale = 2.0
    pixel = round(size * scale)
    pixmap = QPixmap(pixel, pixel)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    s = pixel / 24.0
    pen = QPen(QColor(color))
    pen.setWidthF(1.85 * s)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)

    if name == "close":
        painter.drawLine(QPointF(6.5 * s, 6.5 * s), QPointF(17.5 * s, 17.5 * s))
        painter.drawLine(QPointF(17.5 * s, 6.5 * s), QPointF(6.5 * s, 17.5 * s))
    elif name == "minimize":
        painter.drawLine(QPointF(6.0 * s, 12.5 * s), QPointF(18.0 * s, 12.5 * s))
    elif name == "check":
        painter.drawPolyline(
            [QPointF(5 * s, 12.6 * s), QPointF(9.8 * s, 17.3 * s), QPointF(19 * s, 7.4 * s)]
        )
    elif name == "chevron-down":
        painter.drawPolyline(
            [QPointF(6.5 * s, 9.2 * s), QPointF(12 * s, 14.8 * s), QPointF(17.5 * s, 9.2 * s)]
        )
    elif name == "copy":
        # A solid back sheet and an outline front sheet, with a clean gap
        # carved between them so the icon works on any background.
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(8.2 * s, 4.2 * s, 11.0 * s, 13.6 * s), 2.4 * s, 2.4 * s)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.drawRoundedRect(QRectF(4.7 * s, 7.7 * s, 11.4 * s, 14.5 * s), 3.2 * s, 3.2 * s)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(5.4 * s, 8.4 * s, 10.2 * s, 13.2 * s), 2.3 * s, 2.3 * s)
    elif name == "sliders":
        for y, knob_x in ((7.0, 9.0), (12.0, 15.3), (17.0, 7.4)):
            painter.drawLine(QPointF(3.8 * s, y * s), QPointF(20.2 * s, y * s))
        for y, knob_x in ((7.0, 9.0), (12.0, 15.3), (17.0, 7.4)):
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(Qt.GlobalColor.white)
            painter.drawEllipse(QPointF(knob_x * s, y * s), 2.9 * s, 2.9 * s)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(knob_x * s, y * s), 2.05 * s, 2.05 * s)
    elif name == "arrow-right":
        painter.drawLine(QPointF(4.5 * s, 12 * s), QPointF(19 * s, 12 * s))
        painter.drawPolyline(
            [QPointF(13.3 * s, 6.3 * s), QPointF(19 * s, 12 * s), QPointF(13.3 * s, 17.7 * s)]
        )
    elif name == "pause":
        pen = QPen(QColor(color))
        pen.setWidthF(2.9 * s)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(QPointF(9 * s, 6.5 * s), QPointF(9 * s, 17.5 * s))
        painter.drawLine(QPointF(15 * s, 6.5 * s), QPointF(15 * s, 17.5 * s))
    elif name == "play":
        path = QPainterPath()
        path.moveTo(8 * s, 5.4 * s)
        path.lineTo(19 * s, 12 * s)
        path.lineTo(8 * s, 18.6 * s)
        path.closeSubpath()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawPath(path)
    elif name == "spark":
        path = QPainterPath()
        path.moveTo(12 * s, 2.8 * s)
        path.cubicTo(12.8 * s, 8.3 * s, 15.7 * s, 11.2 * s, 21.2 * s, 12 * s)
        path.cubicTo(15.7 * s, 12.8 * s, 12.8 * s, 15.7 * s, 12 * s, 21.2 * s)
        path.cubicTo(11.2 * s, 15.7 * s, 8.3 * s, 12.8 * s, 2.8 * s, 12 * s)
        path.cubicTo(8.3 * s, 11.2 * s, 11.2 * s, 8.3 * s, 12 * s, 2.8 * s)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPath(path)
    else:
        painter.drawEllipse(QRectF(5 * s, 5 * s, 14 * s, 14 * s))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


@lru_cache(maxsize=128)
def icon(name: str, color: str = "#D3DDF1", size: int = 22) -> QIcon:
    return QIcon(_draw_icon(name, color, size))


def _fallback_logo(size: int) -> QPixmap:
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    gradient = QLinearGradient(0, 0, size, size)
    gradient.setColorAt(0.0, QColor("#5D7CFF"))
    gradient.setColorAt(1.0, QColor("#8A5CFF"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24)
    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", int(size * 0.48))
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "T")
    painter.end()
    return pixmap


def app_icon() -> QIcon:
    for name in ("icon.ico", "icon.png"):
        path = asset_path(name)
        if path.exists():
            loaded = QIcon(str(path))
            if not loaded.isNull():
                return loaded
    return QIcon(_fallback_logo(64))


def logo_pixmap(size: int = 36) -> QPixmap:
    """Crisp logo for HiDPI labels."""
    result = app_icon().pixmap(QSize(size, size))
    if result.isNull():
        return _fallback_logo(size)
    return result
