"""The always-on-top translation overlay."""

from __future__ import annotations

import logging
import math

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QClipboard,
    QColor,
    QCursor,
    QGuiApplication,
    QKeySequence,
    QShortcut,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import languages
from ..config import AppConfig
from ..workers import TranslationService
from .icons import app_icon, icon, logo_pixmap
from .spinner import Spinner

logger = logging.getLogger(__name__)

SHADOW_MARGIN = 24
OVERLAY_WIDTH = 568  # 520 px card + 24 px shadow margin on each side
SOURCE_MIN_HEIGHT = 68
SOURCE_MAX_HEIGHT = 152
RESULT_MIN_HEIGHT = 40
RESULT_MAX_HEIGHT = 272


def _target_button_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动 · 中⇄英  ▾"
    return f"{languages.target_label(code)}  ▾"


def _target_menu_text(code: str) -> str:
    if code == languages.AUTO:
        return "自动（中文 → 英文 / 其他 → 简体中文）"
    return languages.target_label(code)


class TranslationOverlay(QWidget):
    configChanged = Signal()
    settingsRequested = Signal()
    dismissed = Signal()

    def __init__(
        self,
        config: AppConfig,
        service: TranslationService,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.service = service
        self._state = "idle"
        self._request_id: int | None = None
        self._accumulated = ""
        self._last_model = ""
        self._last_target = ""
        self._anchor = QPoint()
        self._anchor_set = False
        self._dragged = False
        self._dragging = False
        self._drag_offset = QPoint()
        self._suppress_source_changes = False

        self.setObjectName("overlayRoot")
        self.setWindowTitle("TransOverlay")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(OVERLAY_WIDTH)

        self._build_ui()
        self._connect_service()
        self._sync_target_button()

    # ------------------------------------------------------------------ build
    def _icon_button(self, name: str, tooltip: str, color: str, object_name: str = "iconButton") -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(object_name)
        button.setFixedSize(30, 30)
        button.setIcon(icon(name, color, 22))
        button.setIconSize(QSize(18, 18))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        button.setToolTip(tooltip)
        return button

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)
        root.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("overlayCard")
        root.addWidget(self.card)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(32)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 155))
        self.card.setGraphicsEffect(shadow)

        card = QVBoxLayout(self.card)
        card.setContentsMargins(24, 19, 24, 17)
        card.setSpacing(0)

        # ---- Header ---------------------------------------------------------
        self.header = QWidget(self.card)
        self.header.setObjectName("overlayHeader")
        self.header.setCursor(Qt.CursorShape.SizeAllCursor)
        self.header.installEventFilter(self)
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        logo = QLabel(self.header)
        logo.setPixmap(logo_pixmap(36))
        logo.setFixedSize(36, 36)
        logo.setScaledContents(True)
        logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        brand = QVBoxLayout()
        brand.setContentsMargins(0, 0, 0, 0)
        brand.setSpacing(0)
        brand_name = QLabel("TransOverlay", self.header)
        brand_name.setObjectName("brandName")
        brand_name.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        brand_tag = QLabel("本地 AI · 划词即译", self.header)
        brand_tag.setObjectName("brandTag")
        brand_tag.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        brand.addWidget(brand_name)
        brand.addWidget(brand_tag)

        self.target_button = QPushButton(self.header)
        self.target_button.setObjectName("pillButton")
        self.target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.target_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.target_button.setMinimumHeight(28)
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

        self.settings_button = self._icon_button(
            "sliders", "设置", "#B7C4DB"
        )
        self.settings_button.clicked.connect(self.settingsRequested.emit)
        self.close_button = self._icon_button(
            "close", "关闭（Esc）", "#A2B0C9", "closeButton"
        )
        self.close_button.clicked.connect(self.dismiss)

        header.addWidget(logo)
        header.addLayout(brand)
        header.addStretch(1)
        header.addWidget(self.target_button)
        header.addWidget(self.settings_button)
        header.addWidget(self.close_button)
        card.addWidget(self.header)
        card.addSpacing(16)

        # ---- Source ---------------------------------------------------------
        self.source_edit = QPlainTextEdit(self.card)
        self.source_edit.setObjectName("sourceEdit")
        self.source_edit.setPlaceholderText("粘贴或输入要翻译的文本…")
        self.source_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.source_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.source_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.source_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.source_edit.setTabChangesFocus(True)
        self.source_edit.document().setDocumentMargin(10)
        self.source_edit.setFixedHeight(SOURCE_MIN_HEIGHT)
        self.source_edit.textChanged.connect(self._on_source_changed)
        self.source_edit.document().documentLayout().documentSizeChanged.connect(
            self._queue_source_fit
        )
        card.addWidget(self.source_edit)
        card.addSpacing(8)

        # ---- Hint + primary action -----------------------------------------
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        self.hint_label = QLabel("Ctrl+Enter 快速翻译", self.card)
        self.hint_label.setObjectName("hintLabel")
        self.hint_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.hint_label.setMinimumHeight(32)
        self.hint_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.translate_button = QPushButton("翻译", self.card)
        self.translate_button.setObjectName("primaryButton")
        self.translate_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.translate_button.setMinimumWidth(98)
        self.translate_button.setMinimumHeight(32)
        self.translate_button.setToolTip("翻译或重新翻译（Ctrl+Enter）")
        self.translate_button.clicked.connect(self._on_translate_clicked)
        action_row.addWidget(self.hint_label)
        action_row.addWidget(self.translate_button)
        card.addLayout(action_row)
        card.addSpacing(12)

        # ---- Result heading -------------------------------------------------
        heading = QHBoxLayout()
        heading.setContentsMargins(0, 0, 0, 0)
        heading.setSpacing(8)
        result_title = QLabel("译文", self.card)
        result_title.setObjectName("resultHeader")
        self.direction_chip = QLabel("", self.card)
        self.direction_chip.setObjectName("directionChip")
        self.direction_chip.hide()
        heading.addWidget(result_title)
        heading.addWidget(self.direction_chip)
        heading.addStretch(1)
        self.copy_button = QPushButton("复制", self.card)
        self.copy_button.setObjectName("ghostButton")
        self.copy_button.setIcon(icon("copy", "#B7C5DF", 20))
        self.copy_button.setIconSize(QSize(16, 16))
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.copy_button.setToolTip("复制译文到剪贴板（Ctrl+Shift+C）")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_translation)
        heading.addWidget(self.copy_button)
        card.addLayout(heading)
        card.addSpacing(4)

        # ---- Result area: exactly one of these is visible -------------------
        self.empty_label = QLabel("译文会显示在这里", self.card)
        self.empty_label.setObjectName("emptyLabel")
        card.addWidget(self.empty_label)

        self.loading_widget = QWidget(self.card)
        loading_layout = QHBoxLayout(self.loading_widget)
        loading_layout.setContentsMargins(0, 7, 0, 7)
        loading_layout.setSpacing(10)
        self.spinner = Spinner(17, "#7EA6FF", self.loading_widget)
        self.loading_label = QLabel("正在翻译…", self.loading_widget)
        self.loading_label.setObjectName("loadingLabel")
        loading_layout.addWidget(self.spinner)
        loading_layout.addWidget(self.loading_label)
        loading_layout.addStretch(1)
        self.loading_widget.hide()
        card.addWidget(self.loading_widget)

        self.result_edit = QPlainTextEdit(self.card)
        self.result_edit.setObjectName("resultEdit")
        self.result_edit.setReadOnly(True)
        self.result_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.result_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.result_edit.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.result_edit.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.result_edit.document().setDocumentMargin(1)
        self.result_edit.setFixedHeight(RESULT_MIN_HEIGHT)
        self.result_edit.document().documentLayout().documentSizeChanged.connect(
            self._queue_result_fit
        )
        self.result_edit.hide()
        card.addWidget(self.result_edit)

        self.error_panel = QFrame(self.card)
        self.error_panel.setObjectName("errorPanel")
        error_layout = QVBoxLayout(self.error_panel)
        error_layout.setContentsMargins(14, 12, 14, 12)
        error_layout.setSpacing(5)
        self.error_title = QLabel("", self.error_panel)
        self.error_title.setObjectName("errorTitle")
        self.error_title.setWordWrap(True)
        self.error_title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.error_hint = QLabel("", self.error_panel)
        self.error_hint.setObjectName("errorHint")
        self.error_hint.setWordWrap(True)
        self.error_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        error_buttons = QHBoxLayout()
        error_buttons.setContentsMargins(0, 4, 0, 0)
        error_buttons.addStretch(1)
        self.retry_button = QPushButton("重试", self.error_panel)
        self.retry_button.setObjectName("secondaryButton")
        self.retry_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.retry_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.retry_button.clicked.connect(self._on_retry_clicked)
        error_buttons.addWidget(self.retry_button)
        error_layout.addWidget(self.error_title)
        error_layout.addWidget(self.error_hint)
        error_layout.addLayout(error_buttons)
        self.error_panel.hide()
        card.addWidget(self.error_panel)

        # ---- Footer ---------------------------------------------------------
        card.addSpacing(14)
        divider = QFrame(self.card)
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        card.addWidget(divider)
        card.addSpacing(11)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.setSpacing(8)
        self.model_label = QLabel("本地模型 · 自动选择", self.card)
        self.model_label.setObjectName("footerLabel")
        self.metrics_label = QLabel("", self.card)
        self.metrics_label.setObjectName("footerMetrics")
        self.metrics_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        footer.addWidget(self.model_label)
        footer.addStretch(1)
        footer.addWidget(self.metrics_label)
        card.addLayout(footer)

        # ---- Timers & shortcuts --------------------------------------------
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.setInterval(1600)
        self._copy_timer.timeout.connect(self._reset_copy_button)

        self._source_fit_timer = QTimer(self)
        self._source_fit_timer.setSingleShot(True)
        self._source_fit_timer.setInterval(0)
        self._source_fit_timer.timeout.connect(self._fit_source_height)
        self._result_fit_timer = QTimer(self)
        self._result_fit_timer.setSingleShot(True)
        self._result_fit_timer.setInterval(0)
        self._result_fit_timer.timeout.connect(self._fit_result_height)

        self._esc_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._esc_shortcut.activated.connect(self.dismiss)
        self._submit_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._submit_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._submit_shortcut.activated.connect(self._on_submit_shortcut)
        self._copy_shortcut = QShortcut(QKeySequence("Ctrl+Shift+C"), self)
        self._copy_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._copy_shortcut.activated.connect(self.copy_translation)

    def _connect_service(self) -> None:
        self.service.meta.connect(self._on_meta)
        self.service.delta.connect(self._on_delta)
        self.service.succeeded.connect(self._on_succeeded)
        self.service.failed.connect(self._on_failed)
        self.service.cancelled.connect(self._on_cancelled)

    # --------------------------------------------------------------- public API
    @property
    def state(self) -> str:
        return self._state

    def has_source(self) -> bool:
        return bool(self.source_edit.toPlainText().strip())

    def apply_config(self, config: AppConfig) -> None:
        self.config = config
        self._sync_target_button()

    def show_for_text(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            self.show_manual()
            return
        self.service.cancel()
        self._request_id = None
        self.spinner.stop()
        self._reset_result_area()
        self._state = "idle"
        self.translate_button.setEnabled(True)
        self.translate_button.setText("翻译")
        self._set_source_text(text)
        self._set_hint(self._default_hint_text(), warn=False)
        self._anchor = QCursor.pos()
        self._anchor_set = True
        self._dragged = False
        self._refresh_size()
        self._position_near_anchor()
        self.show()
        self.raise_()
        self.activateWindow()
        self._begin_translation()

    def show_manual(self, hint: str | None = None) -> None:
        self.service.cancel()
        self._request_id = None
        self.spinner.stop()
        self._reset_result_area()
        self._state = "idle"
        self.translate_button.setEnabled(True)
        self.translate_button.setText("翻译")
        self._set_source_text("")
        self._set_hint(hint or self._default_hint_text(), warn=bool(hint))
        self._anchor = QCursor.pos()
        self._anchor_set = True
        self._dragged = False
        self._refresh_size()
        self._position_near_anchor()
        self.show()
        self.raise_()
        self.activateWindow()
        self.source_edit.setFocus()

    def show_capture_failed(self, hint: str) -> None:
        if not self.isVisible():
            self.show_manual(hint)
            return
        self.raise_()
        self.activateWindow()
        if not self.has_source():
            self.source_edit.setFocus()
        self._set_hint(hint, warn=True)

    def dismiss(self) -> None:
        self.service.cancel()
        self._request_id = None
        self.spinner.stop()
        self.hide()
        self.dismissed.emit()

    def cancel_translation(self, reset_ui: bool = True) -> None:
        self.service.cancel()
        self._request_id = None
        if not reset_ui:
            return
        self.spinner.stop()
        self._reset_result_area()
        self._state = "idle"
        self.translate_button.setEnabled(True)
        self.translate_button.setText("翻译")
        self._set_hint(self._default_hint_text(), warn=False)
        self._refresh_size()

    def retranslate_current(self, force: bool = False) -> None:
        if self._request_id is not None and not force:
            return
        if not self.has_source():
            self._set_hint("请输入要翻译的文本。", warn=True)
            self.source_edit.setFocus()
            return
        self._begin_translation()

    def copy_translation(self) -> None:
        text = self._accumulated.strip() or self.result_edit.toPlainText().strip()
        if not text:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        try:
            app.clipboard().setText(text, QClipboard.Mode.Clipboard)
        except Exception:
            logger.exception("Could not copy translation")
            return
        self.copy_button.setText("已复制")
        self.copy_button.setIcon(icon("check", "#6CE3AC", 20))
        self._copy_timer.start()

    # ------------------------------------------------------------------ actions
    def _on_submit_shortcut(self) -> None:
        self.retranslate_current(force=False)

    def _on_translate_clicked(self) -> None:
        self.retranslate_current(force=False)

    def _on_retry_clicked(self) -> None:
        self.retranslate_current(force=False)

    def _on_target_chosen(self, code: str) -> None:
        if code not in languages.VALID_TARGET_CODES:
            return
        if code == self.config.target_language:
            return
        self.config.target_language = code
        self._sync_target_button()
        self.configChanged.emit()
        if self.has_source():
            self.retranslate_current(force=True)

    def _sync_target_button(self) -> None:
        code = self.config.target_language
        self.target_button.setText(_target_button_text(code))
        self.target_button.setToolTip(f"目标语言：{_target_menu_text(code)}")
        for action_code, action in self._target_actions.items():
            prefix = "✓  " if action_code == code else "    "
            action.setText(prefix + _target_menu_text(action_code))

    # ------------------------------------------------------------- translation
    def _begin_translation(self) -> None:
        text = self.source_edit.toPlainText().strip()
        if not text:
            self._set_hint("请输入要翻译的文本。", warn=True)
            self.source_edit.setFocus()
            return
        limit = int(self.config.max_source_chars)
        if len(text) > limit:
            text_to_send = text[:limit].rstrip()
            hint = f"原文共 {len(text)} 字，仅翻译前 {limit} 字"
            warn = True
        else:
            text_to_send = text
            hint = self._default_hint_text()
            warn = False

        self._copy_timer.stop()
        self._reset_copy_button()
        self._accumulated = ""
        self._last_model = ""
        self._last_target = ""
        self.result_edit.clear()
        self.result_edit.hide()
        self.error_panel.hide()
        self.empty_label.hide()
        self.direction_chip.hide()
        self.direction_chip.clear()
        self.copy_button.setEnabled(False)
        self.metrics_label.clear()
        self.model_label.setText("本地模型 · 正在准备…")
        self._state = "loading"
        self.loading_label.setText("正在翻译…")
        self.spinner.start()
        self.loading_widget.show()
        self.translate_button.setEnabled(False)
        self.translate_button.setText("翻译中…")
        self._set_hint(hint, warn=warn)
        request_id = self.service.translate(text_to_send, self.config.target_language)
        self._request_id = request_id
        self._refresh_size()

    def _on_meta(self, rid: int, model: str, target: str) -> None:
        if rid != self._request_id:
            return
        self._last_model = model
        self._last_target = target
        self.model_label.setText(f"本地模型 · {model}")
        self.direction_chip.setText(f"→ {languages.target_label(target)}")
        self.direction_chip.show()
        self.loading_label.setText("正在生成译文…")
        self._refresh_size()

    def _on_delta(self, rid: int, piece: str) -> None:
        if rid != self._request_id:
            return
        self._accumulated += piece
        if not self._accumulated.strip():
            return
        self.spinner.stop()
        self.loading_widget.hide()
        self.empty_label.hide()
        self.error_panel.hide()
        if not self.result_edit.isVisible():
            self.result_edit.show()
        self.result_edit.setPlainText(self._accumulated)
        cursor = self.result_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.result_edit.setTextCursor(cursor)
        self.result_edit.ensureCursorVisible()
        self._fit_result_height()
        self._refresh_size()

    def _on_succeeded(self, rid: int, elapsed: float) -> None:
        if rid != self._request_id:
            return
        self._request_id = None
        self.spinner.stop()
        final = self._accumulated.strip()
        if not final:
            self._accumulated = ""
            self._show_error("模型没有返回译文", "请重试；若问题持续，请在设置中换用其他模型。")
            return
        self._accumulated = final
        self._state = "done"
        self.loading_widget.hide()
        self.error_panel.hide()
        self.empty_label.hide()
        self.result_edit.setPlainText(final)
        self.result_edit.show()
        cursor = self.result_edit.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.result_edit.setTextCursor(cursor)
        self.result_edit.ensureCursorVisible()
        self.copy_button.setEnabled(True)
        self.translate_button.setEnabled(True)
        self.translate_button.setText("重新翻译")
        self.metrics_label.setText(f"耗时 {elapsed:.1f} s")
        self._fit_result_height()
        self._refresh_size()

    def _on_failed(self, rid: int, message: str, hint: str) -> None:
        if rid != self._request_id:
            return
        self._request_id = None
        self.spinner.stop()
        self._accumulated = ""
        self._show_error(message, hint)

    def _on_cancelled(self, rid: int) -> None:
        if rid != self._request_id:
            return
        self._request_id = None
        self.spinner.stop()
        self.loading_widget.hide()
        self.empty_label.show()
        self.result_edit.hide()
        self.error_panel.hide()
        self.copy_button.setEnabled(False)
        self.translate_button.setEnabled(True)
        self.translate_button.setText("翻译")
        self.metrics_label.clear()
        self._state = "idle"
        self._refresh_size()

    def _show_error(self, message: str, hint: str) -> None:
        self._state = "error"
        self.spinner.stop()
        self.loading_widget.hide()
        self.result_edit.hide()
        self.empty_label.hide()
        self.error_panel.show()
        self.error_title.setText(message)
        self.error_hint.setText(hint)
        self.error_hint.setVisible(bool(hint))
        self.copy_button.setEnabled(False)
        self._reset_copy_button()
        self.translate_button.setEnabled(True)
        self.translate_button.setText("翻译")
        self.metrics_label.clear()
        self.model_label.setText(
            f"本地模型 · {self._last_model}" if self._last_model else "本地模型 · 不可用"
        )
        self._refresh_size()

    # ---------------------------------------------------------------- clipboard
    def _reset_copy_button(self) -> None:
        self.copy_button.setText("复制")
        self.copy_button.setIcon(icon("copy", "#B7C5DF", 20))

    # ---------------------------------------------------------------- text/fits
    def _set_source_text(self, text: str) -> None:
        self._suppress_source_changes = True
        try:
            self.source_edit.setPlainText(text)
            self.source_edit.moveCursor(QTextCursor.MoveOperation.Start)
        finally:
            self._suppress_source_changes = False
        self._fit_source_height()

    def _default_hint_text(self) -> str:
        text = self.source_edit.toPlainText().strip()
        if not text:
            return "Ctrl+Enter 快速翻译"
        return f"Ctrl+Enter 翻译 · {len(text)} 字"

    def _set_hint(self, text: str, warn: bool = False) -> None:
        self.hint_label.setText(text)
        self.hint_label.setStyleSheet("color: #E3AD61;" if warn else "")

    def _on_source_changed(self) -> None:
        if self._suppress_source_changes:
            return
        self._source_fit_timer.start()
        raw = self.source_edit.toPlainText().strip()
        if self._request_id is None and not raw and self._state in ("done", "error"):
            self._reset_result_area()
            self._state = "idle"
            self.translate_button.setEnabled(True)
            self.translate_button.setText("翻译")
            self._set_hint(self._default_hint_text(), warn=False)
            self._refresh_size()
            return
        if self._request_id is None and self._state in ("done", "error"):
            self._set_hint("内容已修改 · Ctrl+Enter 重新翻译", warn=True)
        elif self._request_id is None:
            self._set_hint(self._default_hint_text(), warn=False)

    def _queue_source_fit(self, *_args) -> None:
        self._source_fit_timer.start()

    def _queue_result_fit(self, *_args) -> None:
        self._result_fit_timer.start()

    def _fit_source_height(self) -> None:
        height = self.source_edit.document().documentLayout().documentSize().height()
        target = max(SOURCE_MIN_HEIGHT, min(SOURCE_MAX_HEIGHT, math.ceil(height) + 2))
        if self.source_edit.height() != target:
            self.source_edit.setFixedHeight(target)
            self._refresh_size()

    def _fit_result_height(self) -> None:
        height = self.result_edit.document().documentLayout().documentSize().height()
        target = max(RESULT_MIN_HEIGHT, min(RESULT_MAX_HEIGHT, math.ceil(height) + 4))
        if self.result_edit.height() != target:
            self.result_edit.setFixedHeight(target)
            self._refresh_size()

    def _reset_result_area(self) -> None:
        self._copy_timer.stop()
        self._reset_copy_button()
        self._accumulated = ""
        self._state = "idle"
        self.result_edit.clear()
        self.result_edit.hide()
        self.error_panel.hide()
        self.loading_widget.hide()
        self.spinner.stop()
        self.empty_label.show()
        self.direction_chip.hide()
        self.direction_chip.clear()
        self.copy_button.setEnabled(False)
        self.metrics_label.clear()
        self.model_label.setText("本地模型 · 自动选择")

    # ---------------------------------------------------------------- geometry
    def _refresh_size(self) -> None:
        layout = self.layout()
        if layout is None:
            return
        layout.activate()
        self.adjustSize()
        if self.isVisible():
            self._keep_on_screen()

    def _screen_for_point(self, point: QPoint):
        return QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()

    def _position_near_anchor(self) -> None:
        screen = self._screen_for_point(self._anchor)
        if screen is None:
            return
        available = screen.availableGeometry()
        width, height = self.width(), self.height()
        x = self._anchor.x() + 18
        y = self._anchor.y() + 24
        if x + width > available.x() + available.width() - 10:
            x = self._anchor.x() - width - 16
        if y + height > available.y() + available.height() - 10:
            y = self._anchor.y() - height - 18
        x = max(available.x() + 10, min(x, available.x() + available.width() - width - 10))
        y = max(available.y() + 10, min(y, available.y() + available.height() - height - 10))
        self.move(x, y)

    def _clamp_to_screen(self) -> None:
        screen = QGuiApplication.screenAt(self.frameGeometry().center())
        if screen is None:
            screen = self._screen_for_point(self._anchor) if self._anchor_set else QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        x = max(available.x(), min(self.x(), available.x() + available.width() - self.width()))
        y = max(available.y(), min(self.y(), available.y() + available.height() - self.height()))
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    def _keep_on_screen(self) -> None:
        if not self._dragged and self._anchor_set:
            self._position_near_anchor()
        else:
            self._clamp_to_screen()

    # ------------------------------------------------------------------ events
    def eventFilter(self, watched, event) -> bool:
        if watched is self.header:
            event_type = event.type()
            if event_type == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._dragging = True
                self._dragged = True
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

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QTimer.singleShot(0, self._after_show)

    def _after_show(self) -> None:
        if self.isVisible():
            self._refresh_size()

    def closeEvent(self, event) -> None:
        event.ignore()
        self.dismiss()
