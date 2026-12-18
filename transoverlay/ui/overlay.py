"""Transparent screen-translation overlay window.

The window sits over any part of the screen.  A tiny toolbar is opaque enough
to drag/configure it; everything below it is fully transparent except for
translated paragraph blocks painted in place over the original screen text.
OCR reads the screen *behind* the window because Windows excludes our window
from capture (``SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)``).
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from collections.abc import Callable
from ctypes import wintypes
from functools import lru_cache

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QClipboard,
    QColor,
    QCursor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QShortcut,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizeGrip,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import languages
from ..config import (
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    AppConfig,
)
from ..ocr import RapidOcrEngine
from ..screen_translator import BlockState, ScreenTranslator
from ..workers import TranslationService
from .icons import app_icon, icon, logo_pixmap
from .spinner import Spinner

logger = logging.getLogger(__name__)

TOOLBAR_HEIGHT = 36
GEOMETRY_SAVE_DELAY_MS = 350
COPY_FEEDBACK_MS = 1600
WDA_EXCLUDEFROMCAPTURE = 0x11
ORIGINAL_FONT_FACTOR = 0.88
FONT_WIDTH_CALIBRATION = 0.95
MIN_RENDER_FONT_PX = 8

_STATUS_COLORS = {
    "busy": "#D9E5FB",
    "ok": "#9FEDBF",
    "idle": "#C7D4EA",
    "error": "#FFB4BC",
}


def _exclude_window_from_capture(hwnd: int) -> bool:
    """Hide this window from desktop capture while leaving it visible on screen."""
    if os.name != "nt" or not hwnd or QGuiApplication.platformName() != "windows":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        func = user32.SetWindowDisplayAffinity
        func.argtypes = [wintypes.HWND, wintypes.DWORD]
        func.restype = wintypes.BOOL
        ok = bool(func(hwnd, WDA_EXCLUDEFROMCAPTURE))
        if not ok:
            logger.info(
                "SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE) failed: %s",
                ctypes.get_last_error(),
            )
        return ok
    except Exception:
        logger.exception("Could not exclude overlay from screen capture")
        return False


def _target_button_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动 · 中⇄英  ▾"
    return f"{languages.target_label(code)}  ▾"


def _target_menu_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动（中文 → 英文 / 其他 → 简体中文）"
    return languages.target_label(code)


def _contains_cjk(text: str) -> bool:
    for ch in text:
        cp = ord(ch)
        if (
            0x3040 <= cp <= 0x30FF
            or 0x3400 <= cp <= 0x4DBF
            or 0x4E00 <= cp <= 0x9FFF
            or 0xAC00 <= cp <= 0xD7AF
        ):
            return True
    return False


@lru_cache(maxsize=512)
def _reference_advance_at_100(text: str, cjk: bool) -> float:
    font = QFont("Microsoft YaHei UI" if cjk else "Segoe UI")
    font.setPixelSize(100)
    return QFontMetricsF(font).horizontalAdvance(text)


def estimate_font_px(
    text: str,
    line_rects: tuple[tuple[float, float, float, float], ...],
    canvas_width: float,
    canvas_height: float,
) -> int:
    """Estimate the original nominal font size for one OCR paragraph.

    The OCR box width scales with the length of the recognised text.  Laying
    the same text out with a reference UI font at 100 px and comparing widths
    gives a far more stable size than box height (which varies with ascenders,
    descenders and OCR padding).  Equal-size lines therefore get equal
    translated sizes, while headings stay bigger than body text.  A height
    heuristic is kept as a fallback when metrics are unavailable.
    """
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


class _Toolbar(QWidget):
    """Slim dark strip used to drag and control the transparent window."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        # Rounded top corners; the bottom edge merges with the canvas.
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height() + 20), 12, 12)
        painter.fillPath(path, QColor(8, 12, 21, 238))
        painter.setPen(QPen(QColor(255, 255, 255, 24), 1))
        painter.drawLine(QPointF(0.5, self.height() - 0.5), QPointF(self.width() - 0.5, self.height() - 0.5))
        painter.end()


class TranslationCanvas(QWidget):
    """Paints OCR blocks and their translations over the transparent body."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("translationCanvas")
        self.setMinimumSize(260, 140)
        self._blocks: list[BlockState] = []
        self._result_opacity = 100
        self._hint = "把窗口移到要翻译的屏幕文字上方，点击「翻译」"
        self._error = ""
        self._blinded = False
        self._font_family = "Microsoft YaHei UI"

    def set_blocks(self, blocks: list[BlockState]) -> None:
        self._blocks = list(blocks)
        self.update()

    def set_result_opacity(self, percent: int) -> None:
        self._result_opacity = max(0, min(100, int(percent)))
        self.update()

    def set_hint(self, text: str) -> None:
        self._hint = text
        self.update()

    def set_error(self, text: str) -> None:
        self._error = text
        self.update()

    def set_blinded(self, blinded: bool) -> None:
        """Blank the canvas briefly when OS capture exclusion is unavailable."""
        self._blinded = blinded
        self.update()

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event) -> None:
        if self._blinded:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setPen(QPen(QColor(145, 175, 255, 105), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 9, 9)

        centered = self._centered_block_ids()
        for block in self._blocks:
            self._paint_block(painter, block, centered=block.block_id in centered)

        if self._error:
            self._paint_boxed_text(
                painter,
                self._error,
                fill=QColor(55, 17, 26, 238),
                border=QColor(255, 120, 133, 115),
                color="#FFD9DD",
                font_px=12,
                y=10.0,
            )
        elif not self._blocks:
            self._paint_boxed_text(
                painter,
                self._hint,
                fill=QColor(8, 12, 21, 168),
                border=QColor(255, 255, 255, 24),
                color="#E4EDFC",
                font_px=13,
                center_vertical=True,
            )
        # A small diagonal grip marks the bottom-right resize corner.
        painter.setPen(QPen(QColor(210, 224, 250, 135), 1.3))
        for offset in (4.0, 9.0, 14.0):
            painter.drawLine(
                QPointF(self.width() - 3.0 - offset, self.height() - 3.0),
                QPointF(self.width() - 3.0, self.height() - 3.0 - offset),
            )
        painter.end()

    def _centered_block_ids(self) -> set[int]:
        """Detect centre-aligned headings/authors from page geometry.

        Body lines span nearly the full text column; centred title/author/
        heading blocks are narrower but share the text column's horizontal
        centre.  This lets translated headings stay centred instead of being
        left-aligned at the original glyph start.
        """
        blocks = self._blocks
        if not blocks:
            return set()
        max_width = max(block.rect[2] for block in blocks)
        if max_width <= 0:
            return set()
        wide_centres = sorted(
            block.rect[0] + block.rect[2] / 2.0
            for block in blocks
            if block.rect[2] >= 0.8 * max_width
        )
        if not wide_centres:
            return set()
        content_centre = wide_centres[len(wide_centres) // 2]
        result = set()
        for block in blocks:
            block_centre = block.rect[0] + block.rect[2] / 2.0
            if block.rect[2] < 0.985 * max_width and abs(block_centre - content_centre) <= 0.025:
                result.add(block.block_id)
        return result

    def _paint_block(self, painter: QPainter, block: BlockState, centered: bool = False) -> None:
        width, height = float(self.width()), float(self.height())
        x, y, w, h = block.rect
        rect = QRectF(x * width, y * height, w * width, h * height)
        if rect.width() <= 2 or rect.height() <= 2:
            return
        if block.translation:
            font_px = estimate_font_px(
                block.source,
                block.line_rects or (block.rect,),
                width,
                height,
            )
            layout, total_height = self._build_text_layout(block.translation, font_px, rect.width())
            # Keep the estimated original size whenever possible.  Only shrink
            # when a much longer translation would otherwise spill far outside
            # the original paragraph's vertical area.
            tolerance = max(6.0, rect.height() * 0.25)
            while total_height > rect.height() + tolerance and font_px > MIN_RENDER_FONT_PX:
                font_px -= 1
                layout, total_height = self._build_text_layout(block.translation, font_px, rect.width())
            if len(block.line_rects) >= 2:
                # Multi-line paragraphs keep their original top edge.
                top = rect.top()
            else:
                top = rect.center().y() - total_height / 2.0
            box_top = min(rect.top(), top) - 1.0
            box_bottom = max(rect.bottom(), top + total_height) + 1.0
            background = QRectF(rect.x() - 2.0, box_top, rect.width() + 4.0, box_bottom - box_top)
            alpha = round(255 * self._result_opacity / 100)
            if block.status == "translating":
                border = QColor(125, 165, 255, 200)
            else:
                border = QColor(176, 198, 255, 80)
            painter.setPen(QPen(border, 1.0))
            painter.setBrush(QColor(8, 12, 21, alpha))
            painter.drawRoundedRect(background, 4, 4)
            painter.setPen(QColor("#F7FAFF"))
            offsets = self._line_offsets(layout, rect.width(), centered)
            line_top = 0.0
            for line_index in range(layout.lineCount()):
                line = layout.lineAt(line_index)
                line.draw(
                    painter,
                    QPointF(rect.x() + offsets[line_index], top + line_top),
                )
                line_top += line.height()
            return
        if block.status in ("pending", "translating"):
            pen = QPen(QColor(123, 160, 255, 170), 1.1, Qt.PenStyle.DashLine)
            pen.setDashPattern([4, 3])
            painter.setPen(pen)
            painter.setBrush(QColor(110, 150, 255, 24))
            painter.drawRoundedRect(rect, 5, 5)
        elif block.status == "error":
            painter.setPen(QPen(QColor(255, 130, 142, 190), 1.2))
            painter.setBrush(QColor(255, 100, 115, 25))
            painter.drawRoundedRect(rect, 5, 5)

    def _line_offsets(self, layout: QTextLayout, width: float, centered: bool) -> list[float]:
        """Horizontal offsets that centre each line inside ``width``."""
        if not centered:
            return [0.0] * layout.lineCount()
        return [
            max(0.0, (width - layout.lineAt(index).naturalTextWidth()) / 2.0)
            for index in range(layout.lineCount())
        ]

    def _build_text_layout(self, text: str, pixel_size: int, width: float):
        font = QFont(self._font_family)
        font.setPixelSize(pixel_size)
        font.setWeight(QFont.Weight.Medium)
        layout = QTextLayout(text, font)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        layout.beginLayout()
        total_height = 0.0
        while True:
            line = layout.createLine()
            if not line.isValid():
                break
            line.setLineWidth(width)
            # QTextLayout does not assign explicit vertical positions here in
            # PySide6 (line.y() stayed 0 for every line), which made all wrapped
            # lines paint on top of each other.  Position each line ourselves.
            line.setPosition(QPointF(0.0, total_height))
            total_height += line.height()
        layout.endLayout()
        return layout, total_height

    def _paint_boxed_text(
        self,
        painter: QPainter,
        text: str,
        *,
        fill: QColor,
        border: QColor,
        color: str,
        font_px: int,
        y: float = 10.0,
        center_vertical: bool = False,
    ) -> None:
        font = QFont(self._font_family)
        font.setPixelSize(font_px)
        metrics = QFontMetricsF(font)
        max_width = max(100.0, min(float(self.width()) - 20.0, 520.0))
        padding_x, padding_y = 12.0, 9.0
        bounds = metrics.boundingRect(
            QRectF(0, 0, max_width - 2 * padding_x, 2000.0),
            int(Qt.TextFlag.TextWordWrap) | int(Qt.AlignmentFlag.AlignLeft),
            text,
        )
        box_width = min(max_width, bounds.width() + 2 * padding_x + 2)
        box_height = bounds.height() + 2 * padding_y
        box = QRectF((self.width() - box_width) / 2.0, y, box_width, box_height)
        if center_vertical:
            box.moveTop(max(8.0, (self.height() - box_height) / 2.0))
        painter.setPen(QPen(border, 1.0))
        painter.setBrush(fill)
        painter.drawRoundedRect(box, 9, 9)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(
            box.adjusted(padding_x, padding_y, -padding_x, -padding_y),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            | int(Qt.TextFlag.TextWordWrap),
            text,
        )


class TranslationOverlay(QWidget):
    """The floating transparent window; translation happens only on button click."""

    configChanged = Signal()
    settingsRequested = Signal()
    dismissed = Signal()

    def __init__(
        self,
        config: AppConfig,
        service: TranslationService,
        ocr_engine=None,
        capture_fn: Callable[[], object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.service = service
        self._ocr_engine = ocr_engine or RapidOcrEngine()
        self._capture_override = capture_fn
        self._capture_excluded = False
        self._blocks: list[BlockState] = []
        self._status_text = ""
        self._status_kind = "idle"
        self._geometry_ready = False
        self._track_geometry = False
        self._dragging = False
        self._drag_offset = QPoint()

        self.setObjectName("liveOverlay")
        self.setWindowTitle("TransOverlay · 屏幕翻译")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(GEOMETRY_SAVE_DELAY_MS)
        self._geometry_timer.timeout.connect(self._persist_geometry)
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(COPY_FEEDBACK_MS)
        self._copy_timer.timeout.connect(self._reset_copy_feedback)

        self._build_ui()
        self._translator = ScreenTranslator(
            service,
            self._ocr_engine,
            self._capture_image,
            target_code=config.target_language,
            max_block_chars=config.max_source_chars,
            parent=self,
        )
        self._translator.blocksChanged.connect(self._on_blocks_changed)
        self._translator.statusChanged.connect(self._on_status_changed)
        self._translator.errorChanged.connect(self._on_error_changed)
        self._apply_config(config)
        self._sync_target_button()
        self._on_status_changed("把窗口移到要翻译的文字上方，点击「翻译」", "idle")

    # ------------------------------------------------------------------- UI
    def _icon_button(
        self,
        name: str,
        tooltip: str,
        color: str,
        object_name: str = "iconButton",
    ) -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(object_name)
        button.setFixedSize(26, 26)
        button.setIcon(icon(name, color, 22))
        button.setIconSize(QSize(16, 16))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setToolTip(tooltip)
        return button

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.toolbar = _Toolbar(self)
        self.toolbar.setFixedHeight(TOOLBAR_HEIGHT)
        self.toolbar.setCursor(Qt.CursorShape.SizeAllCursor)
        self.toolbar.installEventFilter(self)
        bar = QHBoxLayout(self.toolbar)
        bar.setContentsMargins(10, 4, 6, 4)
        bar.setSpacing(5)

        logo = QLabel(self.toolbar)
        logo.setPixmap(logo_pixmap(22))
        logo.setFixedSize(22, 22)
        logo.setScaledContents(True)
        logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        brand = QLabel("TransOverlay", self.toolbar)
        brand.setObjectName("liveBrandName")
        brand.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.spinner = Spinner(13, "#8DB4FF", self.toolbar)
        self.spinner.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.status_label = QLabel("准备就绪", self.toolbar)
        self.status_label.setObjectName("liveStatusLabel")
        self.status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status_label.setMinimumWidth(20)
        self.status_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self.target_button = QPushButton(self.toolbar)
        self.target_button.setObjectName("glassPillButton")
        self.target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.target_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.target_button.setMinimumHeight(26)
        self.target_button.setToolTip("选择译文的目标语言")
        self.target_menu = QMenu(self.target_button)
        self._target_actions: dict[str, object] = {}
        for target in languages.TARGETS:
            action = self.target_menu.addAction(_target_menu_text(target.code))
            action.setData(target.code)
            action.triggered.connect(
                lambda _checked=False, code=target.code: self._on_target_chosen(code)
            )
            self._target_actions[target.code] = action
        self.target_button.setMenu(self.target_menu)

        self.copy_button = self._icon_button("copy", "复制全部译文", "#DCE7FA")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_translations)
        self.translate_button = QPushButton("翻译", self.toolbar)
        self.translate_button.setObjectName("glassPrimaryButton")
        self.translate_button.setIcon(icon("spark", "#FFFFFF", 20))
        self.translate_button.setIconSize(QSize(14, 14))
        self.translate_button.setFixedSize(86, 26)
        self.translate_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.translate_button.setToolTip("抓取窗口背面的屏幕文字并翻译（Ctrl+Enter）")
        self.translate_button.clicked.connect(self.translate_now)
        self.settings_button = self._icon_button("sliders", "设置", "#E4ECFB")
        self.settings_button.clicked.connect(self.settingsRequested.emit)
        self.close_button = self._icon_button(
            "close", "隐藏悬浮窗（Esc）", "#DCE7FA", "closeButton"
        )
        self.close_button.clicked.connect(self.hide_window)

        bar.addWidget(logo)
        bar.addWidget(brand)
        bar.addSpacing(3)
        bar.addWidget(self.spinner)
        bar.addWidget(self.status_label, 1)
        bar.addWidget(self.target_button)
        bar.addWidget(self.translate_button)
        bar.addWidget(self.copy_button)
        bar.addWidget(self.settings_button)
        bar.addWidget(self.close_button)
        root.addWidget(self.toolbar)

        self.canvas = TranslationCanvas(self)
        root.addWidget(self.canvas, 1)

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(16, 16)
        self._grip.setToolTip("拖动调整悬浮窗大小")
        self._grip.setStyleSheet("QSizeGrip { background: transparent; border: none; }")

        self._esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._esc_shortcut.activated.connect(self.hide_window)
        self._copy_shortcut = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._copy_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._copy_shortcut.activated.connect(self.copy_translations)
        self._translate_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._translate_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._translate_shortcut.activated.connect(self.translate_now)

    # ---------------------------------------------------------------- config
    def _apply_config(self, config: AppConfig) -> None:
        self.config = config
        self.canvas.set_result_opacity(config.result_opacity)

    def apply_config(self, config: AppConfig) -> None:
        self._apply_config(config)
        self._sync_target_button()

    def _on_target_chosen(self, code: str) -> None:
        if code not in languages.VALID_TARGET_CODES or code == self.config.target_language:
            return
        self.config.target_language = code
        self._sync_target_button()
        self.configChanged.emit()
        self._translator.set_target_code(code)
        self._translator.reset("目标语言已切换 · 点击「翻译」重新识别")

    def _sync_target_button(self) -> None:
        code = self.config.target_language
        self.target_button.setText(_target_button_text(code))
        self.target_button.setToolTip(f"目标语言：{_target_menu_text(code)}")
        for action_code, action in self._target_actions.items():
            prefix = "✓  " if action_code == code else "    "
            action.setText(prefix + _target_menu_text(action_code))

    def translate_now(self) -> None:
        """Button/shortcut entry point: capture, OCR and translate once."""
        self._translator.translate_now()

    def reset_for_settings(self, message: str = "设置已更新 · 点击「翻译」重新开始") -> None:
        """Settings changed: cancel any work and clear stale translations."""
        self._translator.set_target_code(self.config.target_language)
        self._translator.reset(message)

    # --------------------------------------------------------------- visibility
    def show_window(self) -> None:
        if self.isVisible():
            self.raise_()
            self.activateWindow()
            self.setFocus()
            return
        if not self._geometry_ready:
            self._place_window()
            self._geometry_ready = True
        else:
            self._ensure_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus()
        if not self._capture_excluded:
            self._capture_excluded = _exclude_window_from_capture(int(self.winId()))
            if not self._capture_excluded and self._capture_override is None:
                logger.info("Capture exclusion unavailable; using blank-canvas fallback")
        self._sync_activity_indicator()
        QTimer.singleShot(0, self._enable_geometry_tracking)

    def hide_window(self) -> None:
        if not self.isVisible():
            return
        self.flush_geometry()
        self._sync_activity_indicator()
        self.hide()
        self.dismissed.emit()

    # Kept as an alias for scripts/tests.
    dismiss = hide_window

    def toggle_window(self) -> None:
        if self.isVisible():
            self.hide_window()
        else:
            self.show_window()

    def shutdown(self) -> None:
        self.flush_geometry()
        self._translator.cancel()

    def _enable_geometry_tracking(self) -> None:
        self._track_geometry = True

    def _sync_activity_indicator(self) -> None:
        active = self.isVisible() and self._translator.busy
        if active:
            self.spinner.show()
            self.spinner.start()
        else:
            self.spinner.stop()
            self.spinner.hide()

    # ---------------------------------------------------------- translator events
    def _on_blocks_changed(self, blocks) -> None:
        self._blocks = list(blocks)
        self.canvas.set_blocks(self._blocks)
        has_translation = any(
            block.status == "done" and block.translation.strip() for block in self._blocks
        )
        self.copy_button.setEnabled(has_translation)
        if not has_translation and self._copy_timer.isActive():
            self._copy_timer.stop()
            self._reset_copy_feedback()

    def _on_status_changed(self, text: str, kind: str) -> None:
        self._status_text = text
        self._status_kind = kind
        self._refresh_status_label()
        self.status_label.setToolTip(text)
        if kind == "busy":
            self.translate_button.setEnabled(False)
            self.translate_button.setText("翻译中…")
        else:
            self.translate_button.setEnabled(True)
            self.translate_button.setText("重试" if kind == "error" else "翻译")
        self._sync_activity_indicator()

    def _on_error_changed(self, text: str) -> None:
        self.canvas.set_error(text)

    def _refresh_status_label(self) -> None:
        color = _STATUS_COLORS.get(self._status_kind, _STATUS_COLORS["idle"])
        self.status_label.setStyleSheet(f"color: {color};")
        width = max(20, self.status_label.width() - 2)
        elided = self.status_label.fontMetrics().elidedText(
            self._status_text, Qt.TextElideMode.ElideRight, width
        )
        self.status_label.setText(elided)

    # ------------------------------------------------------------- clipboard
    def copy_translations(self) -> None:
        text = "\n\n".join(
            block.translation.strip()
            for block in self._blocks
            if block.status == "done" and block.translation.strip()
        )
        if not text:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        try:
            app.clipboard().setText(text, QClipboard.Mode.Clipboard)
        except Exception:
            logger.exception("Could not copy translations")
            return
        self.copy_button.setIcon(icon("check", "#78E4B0", 22))
        self.copy_button.setToolTip("已复制全部译文")
        self._copy_timer.start()

    def _reset_copy_feedback(self) -> None:
        self.copy_button.setIcon(icon("copy", "#DCE7FA", 22))
        self.copy_button.setToolTip("复制全部译文")

    # ---------------------------------------------------------------- geometry
    def _place_window(self) -> None:
        config = self.config
        saved_x, saved_y = config.window_x, config.window_y
        screen = None
        if saved_x is not None and saved_y is not None:
            screen = QGuiApplication.screenAt(QPoint(saved_x + 20, saved_y + 20))
        if screen is None:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(config.window_width, config.window_height)
            return
        available = screen.availableGeometry()
        width = max(MIN_WINDOW_WIDTH, min(config.window_width, available.width() - 24))
        height = max(MIN_WINDOW_HEIGHT, min(config.window_height, available.height() - 24))
        self.resize(width, height)
        if screen is not None and saved_x is not None and saved_y is not None and QGuiApplication.screenAt(QPoint(saved_x + 20, saved_y + 20)) is not None:
            x, y = saved_x, saved_y
        else:
            x = available.x() + available.width() - width - 72
            y = available.y() + 96
        x = max(available.x() + 6, min(x, available.x() + available.width() - width - 6))
        y = max(available.y() + 6, min(y, available.y() + available.height() - height - 6))
        self.move(x, y)

    def _ensure_on_screen(self) -> None:
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        x = max(available.x() + 4, min(self.x(), available.x() + available.width() - self.width() - 4))
        y = max(available.y() + 4, min(self.y(), available.y() + available.height() - self.height() - 4))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _persist_geometry(self) -> None:
        if not self._geometry_ready:
            return
        config = self.config
        values = (self.x(), self.y(), self.width(), self.height())
        current = (config.window_x, config.window_y, config.window_width, config.window_height)
        if values == current:
            return
        config.window_x, config.window_y, config.window_width, config.window_height = values
        self.configChanged.emit()

    def flush_geometry(self) -> None:
        if self._geometry_timer.isActive():
            self._geometry_timer.stop()
        if self._track_geometry and self._geometry_ready:
            self._persist_geometry()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._grip.move(self.width() - 18, self.height() - 18)
        self._grip.raise_()
        self._refresh_status_label()
        if self._track_geometry and self.isVisible():
            self._geometry_timer.start()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        if self._track_geometry and self.isVisible():
            self._geometry_timer.start()

    # ---------------------------------------------------------------- capture
    def _capture_image(self):
        if self._capture_override is not None:
            return self._capture_override()
        if not self.isVisible():
            return None
        origin = self.canvas.mapToGlobal(QPoint(0, 0))
        width, height = self.canvas.width(), self.canvas.height()
        if width < 16 or height < 16:
            return None
        blinded = not self._capture_excluded
        if blinded:
            # Fallback for Windows versions without WDA_EXCLUDEFROMCAPTURE:
            # blank the canvas so the grab sees only what is behind the window.
            self.canvas.set_blinded(True)
            QGuiApplication.processEvents()
            time.sleep(0.06)
        try:
            screen = (
                QGuiApplication.screenAt(origin + QPoint(width // 2, height // 2))
                or self.screen()
                or QGuiApplication.primaryScreen()
            )
            if screen is None:
                return None
            pixmap = screen.grabWindow(0, origin.x(), origin.y(), width, height)
            if pixmap.isNull():
                return None
            image = pixmap.toImage()
            return None if image.isNull() else image
        finally:
            if blinded:
                self.canvas.set_blinded(False)
                self.canvas.update()

    # ------------------------------------------------------------------ events
    def eventFilter(self, watched, event) -> bool:
        if watched is self.toolbar:
            event_type = event.type()
            if event_type == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._dragging = True
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
                return True
            if event_type == QEvent.Type.MouseMove and self._dragging:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    self.move(event.globalPosition().toPoint() - self._drag_offset)
                    event.accept()
                    return True
                self._dragging = False
            if event_type == QEvent.Type.MouseButtonRelease and self._dragging:
                self._dragging = False
                event.accept()
                return True
        return super().eventFilter(watched, event)

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide_window()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_window()
            event.accept()
            return
        super().keyPressEvent(event)
