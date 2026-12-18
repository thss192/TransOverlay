"""Transparent screen-translation overlay window.

The window sits over any part of the screen.  A tiny toolbar is opaque enough
to drag/configure it; everything below it is fully transparent except for
translated paragraph blocks painted in place over the original screen text.
When the user clicks Translate, the canvas (already empty at that point) is
blanked for a single screen grab, then restored.  The window stays visible to
normal screenshot tools, and OCR never reads its own translated text.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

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

from .. import __version__, languages
from ..config import (
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    AppConfig,
)
from ..layout import (
    centered_block_ids,
    estimate_font_px,
    layout_translation_in_slots,
    slot_font,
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

_STATUS_COLORS = {
    "busy": "#D9E5FB",
    "ok": "#9FEDBF",
    "idle": "#C7D4EA",
    "error": "#FFB4BC",
}


def _target_button_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动 · 中⇄英  ▾"
    return f"{languages.target_label(code)}  ▾"


def _target_menu_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动（中文 → 英文 / 其他 → 简体中文）"
    return languages.target_label(code)


class _Toolbar(QWidget):
    """Slim dark strip used to drag and control the transparent window."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        # Rounded top corners; the bottom edge merges with the canvas.
        path.addRoundedRect(QRectF(0, 0, self.width(), self.height() + 20), 12, 12)
        painter.fillPath(path, QColor(8, 12, 21, 238))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(145, 176, 255, 215), 1.35))
        outline = QPainterPath()
        outline.addRoundedRect(QRectF(0.7, 0.7, self.width() - 1.4, self.height() + 20), 12, 12)
        painter.drawPath(outline)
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
        self._show_blocks = True
        self._hint = "把窗口移到要翻译的屏幕文字上方，点击「翻译」"
        self._error = ""
        self._blinded = False
        self._font_family = "Microsoft YaHei UI"

    def set_blocks(self, blocks: list[BlockState]) -> None:
        self._blocks = list(blocks)
        self.update()

    def set_hint(self, text: str) -> None:
        self._hint = text
        self.update()

    def set_error(self, text: str) -> None:
        self._error = text
        self.update()

    def set_blinded(self, blinded: bool) -> None:
        """Blank the canvas for a single screen grab so only the content behind remains."""
        self._blinded = blinded
        self.update()

    def set_show_blocks(self, shown: bool) -> None:
        """Temporarily reveal the untouched screen behind the translation blocks."""
        self._show_blocks = shown
        self.update()

    # ------------------------------------------------------------------ paint
    def paintEvent(self, event) -> None:
        if self._blinded:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.8, 0.8, -0.8, -0.8)
        painter.setPen(QPen(QColor(145, 176, 255, 215), 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 10, 10)

        if self._show_blocks:
            centered = centered_block_ids(self._blocks)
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

    def render_slots(self):
        """Return the independent per-line render slots for the current blocks."""
        width, height = float(self.width()), float(self.height())
        centered = centered_block_ids(self._blocks)
        output = []
        for block in self._blocks:
            if not block.translation.strip():
                continue
            line_rects = block.line_rects or (block.rect,)
            font_source = "\n".join(block.line_texts) if block.line_texts else block.source
            font_px = estimate_font_px(font_source, line_rects, width, height)
            result = layout_translation_in_slots(
                block.translation,
                line_rects,
                font_px=font_px,
                centered=block.block_id in centered,
                canvas_width=width,
                canvas_height=height,
            )
            output.extend(result.slots)
        return output

    def _paint_block(self, painter: QPainter, block: BlockState, centered: bool = False) -> None:
        width, height = float(self.width()), float(self.height())
        x, y, w, h = block.rect
        rect = QRectF(x * width, y * height, w * width, h * height)
        if rect.width() <= 2 or rect.height() <= 2:
            return
        if block.translation:
            line_rects = block.line_rects or (block.rect,)
            font_source = "\n".join(block.line_texts) if block.line_texts else block.source
            font_px = estimate_font_px(font_source, line_rects, width, height)
            slot_layout = layout_translation_in_slots(
                block.translation,
                line_rects,
                font_px=font_px,
                centered=centered,
                canvas_width=width,
                canvas_height=height,
            )
            border = (
                QColor(125, 165, 255, 180)
                if block.status == "translating"
                else QColor(176, 198, 255, 70)
            )
            drawable = []
            for slot in slot_layout.slots:
                sx, sy, sw, sh = slot.rect
                slot_rect = QRectF(sx * width, sy * height, sw * width, sh * height)
                if slot_rect.width() <= 2 or slot_rect.height() <= 2:
                    continue
                # One opaque backing per source line slot.  It is derived only
                # from this slot's rectangle, never from a paragraph union.
                background = slot_rect.adjusted(-1.2, -1.0, 1.2, 1.0)
                drawable.append((slot, slot_rect, background))
            # Two passes are required: tightly spaced OCR line boxes overlap
            # vertically.  Painting a slot's background directly before its
            # text made the *next* slot's background cover the descenders of
            # the previous line.  Paint every backing first, then every text.
            for slot, _slot_rect, background in drawable:
                painter.setPen(QPen(border, 0.8))
                painter.setBrush(QColor(8, 12, 21))
                painter.drawRoundedRect(background, 3.0, 3.0)
            for slot, slot_rect, _background in drawable:
                if not slot.text:
                    continue
                painter.setPen(QColor("#F7FAFF"))
                painter.setFont(slot_font(slot.font_px))
                flags = Qt.AlignmentFlag.AlignVCenter | (
                    Qt.AlignmentFlag.AlignHCenter if centered else Qt.AlignmentFlag.AlignLeft
                )
                painter.drawText(slot_rect.adjusted(1.0, 0.0, -1.0, 0.0), int(flags), slot.text)
            return
        for slot_rect in block.line_rects or (block.rect,):
            sx, sy, sw, sh = slot_rect
            line_rect = QRectF(sx * width, sy * height, sw * width, sh * height)
            if block.status in ("pending", "translating"):
                pen = QPen(QColor(123, 160, 255, 170), 1.1, Qt.PenStyle.DashLine)
                pen.setDashPattern([4, 3])
                painter.setPen(pen)
                painter.setBrush(QColor(110, 150, 255, 24))
                painter.drawRoundedRect(line_rect, 4, 4)
            elif block.status == "error":
                painter.setPen(QPen(QColor(255, 130, 142, 190), 1.2))
                painter.setBrush(QColor(255, 100, 115, 25))
                painter.drawRoundedRect(line_rect, 4, 4)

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
    textModeRequested = Signal()
    quitRequested = Signal()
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
        self._blocks: list[BlockState] = []
        self._show_translation = True
        self._status_text = ""
        self._status_kind = "idle"
        self._geometry_ready = False
        self._track_geometry = False
        self._dragging = False
        self._drag_offset = QPoint()

        self.setObjectName("liveOverlay")
        self.setWindowTitle(f"TransOverlay {__version__} · 屏幕翻译")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Window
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
        self.brand_label = brand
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
        self.translate_button.clicked.connect(self._on_translate_button_clicked)
        self.show_translation_button = QPushButton("原文", self.toolbar)
        self.show_translation_button.setObjectName("glassPillButton")
        self.show_translation_button.setFixedSize(52, 26)
        self.show_translation_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_translation_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_translation_button.setToolTip("隐藏译文，查看未翻译的原文")
        self.show_translation_button.clicked.connect(self.toggle_translation_visibility)
        self.show_translation_button.setVisible(False)
        self.text_mode_button = QPushButton("文本", self.toolbar)
        self.text_mode_button.setObjectName("glassPillButton")
        self.text_mode_button.setFixedSize(48, 26)
        self.text_mode_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.text_mode_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.text_mode_button.setToolTip("切换到传统文本翻译界面")
        self.text_mode_button.clicked.connect(self.textModeRequested.emit)
        self.settings_button = self._icon_button("sliders", "设置", "#E4ECFB")
        self.settings_button.clicked.connect(self.settingsRequested.emit)
        self.minimize_button = self._icon_button(
            "minimize", "最小化（可在任务栏恢复）", "#DCE7FA"
        )
        self.minimize_button.clicked.connect(self.minimize_window)
        self.close_button = self._icon_button(
            "close", "退出 TransOverlay（Esc 仅隐藏到托盘）", "#DCE7FA", "closeButton"
        )
        self.close_button.clicked.connect(self.quitRequested.emit)

        bar.addWidget(logo)
        bar.addWidget(brand)
        bar.addSpacing(3)
        bar.addWidget(self.spinner)
        bar.addWidget(self.status_label, 1)
        bar.addWidget(self.target_button)
        bar.addWidget(self.text_mode_button)
        bar.addWidget(self.translate_button)
        bar.addWidget(self.show_translation_button)
        bar.addWidget(self.copy_button)
        bar.addWidget(self.settings_button)
        bar.addWidget(self.minimize_button)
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
        self._translate_shortcut.activated.connect(self._on_translate_button_clicked)

    # ---------------------------------------------------------------- config
    def _apply_config(self, config: AppConfig) -> None:
        self.config = config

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

    def _on_translate_button_clicked(self) -> None:
        if self._translator.busy:
            self.cancel_translation()
        else:
            self.translate_now()

    def cancel_translation(self) -> None:
        if not self._translator.busy:
            return
        self._translator.cancel()
        self._on_status_changed("翻译已取消 · 点击「翻译」重新开始", "idle")

    def toggle_translation_visibility(self) -> None:
        if not any(block.status == "done" and block.translation.strip() for block in self._blocks):
            return
        self._show_translation = not self._show_translation
        self.canvas.set_show_blocks(self._show_translation)
        self._sync_show_translation_button()

    def _sync_show_translation_button(self) -> None:
        if self._show_translation:
            self.show_translation_button.setText("原文")
            self.show_translation_button.setToolTip("隐藏当前译文，查看未翻译的原文")
        else:
            self.show_translation_button.setText("译文")
            self.show_translation_button.setToolTip("显示当前译文")

    def reset_for_settings(self, message: str = "设置已更新 · 点击「翻译」重新开始") -> None:
        """Settings changed: cancel any work and clear stale translations."""
        self._translator.set_target_code(self.config.target_language)
        self._translator.reset(message)

    # --------------------------------------------------------------- visibility
    def show_window(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        if self.isVisible():
            self.raise_()
            self.activateWindow()
            self.setFocus()
            self._sync_activity_indicator()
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
        self._sync_activity_indicator()
        QTimer.singleShot(0, self._enable_geometry_tracking)

    def minimize_window(self) -> None:
        if not self.isVisible():
            return
        self.flush_geometry()
        self.showMinimized()

    def hide_window(self) -> None:
        if not self.isVisible():
            return
        self.flush_geometry()
        self._sync_activity_indicator()
        self.hide()
        self.dismissed.emit()

    def suspend_for_text_mode(self) -> None:
        """Hide the overlay for the text-translate mode without treating it as close."""
        if self.isVisible():
            self.flush_geometry()
            self.hide()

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
        self.show_translation_button.setVisible(has_translation)
        if not has_translation:
            self._show_translation = True
            self.canvas.set_show_blocks(True)
        self._sync_show_translation_button()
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
            self.translate_button.setEnabled(True)
            self.translate_button.setText("取消")
            self.translate_button.setToolTip("取消当前的识别/翻译任务（Ctrl+Enter）")
        else:
            self.translate_button.setEnabled(True)
            self.translate_button.setText("重试" if kind == "error" else "翻译")
            self.translate_button.setToolTip("抓取窗口背面的屏幕文字并翻译（Ctrl+Enter）")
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
        # With all post-translation controls visible the compact toolbar needs
        # more room than the 620px default.  Drop the redundant word-mark (the
        # logo remains) on narrow windows instead of squeezing the controls.
        self.brand_label.setVisible(self.width() >= 730)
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
        # The canvas was cleared as soon as the Translate button was pressed.
        # Blank it explicitly for the grab so even a border/hint/old frame can
        # never feed back into OCR, then restore it immediately.  We do not use
        # SetWindowDisplayAffinity: the overlay must stay visible to normal
        # screenshot tools.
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
        event.accept()
        self.quitRequested.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_window()
            event.accept()
            return
        super().keyPressEvent(event)
