"""Traditional text translation window (type / paste text and translate)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QClipboard, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, languages
from ..workers import TranslationService
from .icons import app_icon, logo_pixmap


class TextTranslateWindow(QWidget):
    """A conventional source → translation text interface.

    It owns a private TranslationService, so switching between this window and
    the screen-capture overlay never cancels the other mode's request.
    """

    screenModeRequested = Signal()

    def __init__(
        self,
        service: TranslationService,
        target_code: str = "auto",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.target_code = target_code if target_code in languages.VALID_TARGET_CODES else "auto"
        self._request_id: int | None = None
        self._draft = ""
        self._busy = False
        self._placed = False
        self._copy_reset_timer = QTimer(self)
        self._copy_reset_timer.setSingleShot(True)
        self._copy_reset_timer.setInterval(1400)
        self._copy_reset_timer.timeout.connect(self._reset_copy_label)

        self.setWindowTitle(f"TransOverlay {__version__} · 文本翻译")
        self.setWindowIcon(app_icon())
        self.resize(860, 640)
        self.setMinimumSize(640, 480)
        self._build_ui()
        self._bind_service()
        self.set_target_code(self.target_code)

        self._translate_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._translate_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._translate_shortcut.activated.connect(self.translate_now)
        self._escape_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._escape_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._escape_shortcut.activated.connect(self.screenModeRequested.emit)

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(0)
        card = QFrame(self)
        card.setObjectName("settingsCard")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setSpacing(12)
        logo = QLabel(card)
        logo.setPixmap(logo_pixmap(38))
        logo.setFixedSize(38, 38)
        header.addWidget(logo)
        title_column = QVBoxLayout()
        title_column.setSpacing(1)
        title = QLabel("文本翻译", card)
        title.setObjectName("dialogTitle")
        subtitle = QLabel("输入或粘贴文字，使用本机 Ollama 模型翻译", card)
        subtitle.setObjectName("dialogSubtitle")
        title_column.addWidget(title)
        title_column.addWidget(subtitle)
        header.addLayout(title_column)
        header.addStretch(1)
        self.screen_button = QPushButton("返回屏幕翻译", card)
        self.screen_button.setObjectName("secondaryButton")
        self.screen_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.screen_button.setToolTip("切回截屏翻译悬浮窗（Esc）")
        self.screen_button.clicked.connect(self.screenModeRequested.emit)
        header.addWidget(self.screen_button)
        layout.addLayout(header)

        target_row = QHBoxLayout()
        target_row.setSpacing(8)
        target_label = QLabel("目标语言", card)
        target_label.setObjectName("fieldLabel")
        self.target_combo = QComboBox(card)
        self.target_combo.setMinimumWidth(190)
        for target in languages.TARGETS:
            self.target_combo.addItem(languages.target_label(target.code), target.code)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        target_row.addWidget(target_label)
        target_row.addWidget(self.target_combo)
        target_row.addStretch(1)
        hint = QLabel("Ctrl+Enter 翻译 · Esc 返回屏幕翻译", card)
        hint.setObjectName("hintLabel")
        target_row.addWidget(hint)
        layout.addLayout(target_row)

        source_header = QLabel("原文", card)
        source_header.setObjectName("resultHeader")
        layout.addWidget(source_header)
        self.source_edit = QPlainTextEdit(card)
        self.source_edit.setObjectName("sourceEdit")
        self.source_edit.setPlaceholderText("在这里输入或粘贴要翻译的文字…")
        self.source_edit.setMinimumHeight(140)
        self.source_edit.setTabChangesFocus(True)
        layout.addWidget(self.source_edit, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.status_label = QLabel("输入文字后点击「翻译」", card)
        self.status_label.setObjectName("hintLabel")
        actions.addWidget(self.status_label, 1)
        self.copy_button = QPushButton("复制译文", card)
        self.copy_button.setObjectName("secondaryButton")
        self.copy_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self._copy_result)
        actions.addWidget(self.copy_button)
        self.translate_button = QPushButton("翻译", card)
        self.translate_button.setObjectName("primaryButton")
        self.translate_button.setMinimumWidth(96)
        self.translate_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.translate_button.setToolTip("翻译上面的文字（Ctrl+Enter）")
        self.translate_button.clicked.connect(self.translate_now)
        actions.addWidget(self.translate_button)
        layout.addLayout(actions)

        result_header = QLabel("译文", card)
        result_header.setObjectName("resultHeader")
        layout.addWidget(result_header)
        self.result_edit = QPlainTextEdit(card)
        self.result_edit.setObjectName("resultEdit")
        self.result_edit.setPlaceholderText("译文会显示在这里…")
        self.result_edit.setReadOnly(True)
        self.result_edit.setMinimumHeight(150)
        layout.addWidget(self.result_edit, 1)

    def _bind_service(self) -> None:
        self.service.meta.connect(self._on_meta)
        self.service.delta.connect(self._on_delta)
        self.service.succeeded.connect(self._on_succeeded)
        self.service.failed.connect(self._on_failed)
        self.service.cancelled.connect(self._on_cancelled)

    # ---------------------------------------------------------------- target
    def _on_target_changed(self, index: int) -> None:
        code = self.target_combo.itemData(index)
        if code:
            self.target_code = str(code)
            self._hide_error()

    def set_target_code(self, code: str) -> None:
        if code not in languages.VALID_TARGET_CODES:
            return
        index = self.target_combo.findData(code)
        if index >= 0:
            self.target_combo.blockSignals(True)
            self.target_combo.setCurrentIndex(index)
            self.target_combo.blockSignals(False)
            self.target_code = code

    # ------------------------------------------------------------- translating
    def _set_status(self, text: str, *, error: bool = False) -> None:
        self.status_label.setText(text)
        self.status_label.setToolTip(text)
        self.status_label.setStyleSheet("color: #FF9DA5;" if error else "")

    def _hide_error(self) -> None:
        if self._busy:
            return
        style = self.status_label.styleSheet()
        if style:
            self.status_label.setStyleSheet("")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.translate_button.setEnabled(not busy)
        self.translate_button.setText("翻译中…" if busy else "翻译")
        self.target_combo.setEnabled(not busy)
        self.copy_button.setEnabled((not busy) and bool(self._draft.strip()))

    def translate_now(self) -> None:
        if self._busy:
            return
        text = self.source_edit.toPlainText().strip()
        if not text:
            self._set_status("请先输入要翻译的文字", error=True)
            self.source_edit.setFocus()
            return
        self._draft = ""
        self.result_edit.clear()
        self.copy_button.setEnabled(False)
        self._hide_error()
        self._set_status("正在发送到本地模型…")
        self._set_busy(True)
        self._request_id = self.service.translate(text, self.target_code)

    def _is_current(self, rid: int) -> bool:
        return self._request_id == rid

    def _on_meta(self, rid: int, model: str, target: str) -> None:
        if not self._is_current(rid):
            return
        self._set_status(f"正在用 {model} 翻译…")

    def _on_delta(self, rid: int, piece: str) -> None:
        if not self._is_current(rid):
            return
        self._draft += piece
        self.result_edit.setPlainText(self._draft)
        cursor = self.result_edit.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.result_edit.setTextCursor(cursor)

    def _on_succeeded(self, rid: int, elapsed: float) -> None:
        if not self._is_current(rid):
            return
        self._request_id = None
        final = self._draft.strip()
        self._draft = final
        self.result_edit.setPlainText(final)
        self._set_busy(False)
        self._set_status(f"已翻译 · {len(final)} 字符")

    def _on_failed(self, rid: int, message: str, hint: str) -> None:
        if not self._is_current(rid):
            return
        self._request_id = None
        self._draft = ""
        self.result_edit.clear()
        self._set_busy(False)
        self._set_status(f"{message} {hint}".strip(), error=True)

    def _on_cancelled(self, rid: int) -> None:
        if not self._is_current(rid):
            return
        self._request_id = None
        self._set_busy(False)
        self._set_status("翻译已取消")

    def cancel_current(self) -> None:
        self._request_id = None
        self._draft = ""
        self.service.cancel()
        self._set_busy(False)

    # ---------------------------------------------------------------- actions
    def _copy_result(self) -> None:
        text = self.result_edit.toPlainText().strip()
        if not text:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        app.clipboard().setText(text, QClipboard.Mode.Clipboard)
        self.copy_button.setText("已复制")
        self._copy_reset_timer.start()

    def _reset_copy_label(self) -> None:
        self.copy_button.setText("复制译文")

    # ----------------------------------------------------------------- events
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._placed:
            self._placed = True
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                area = screen.availableGeometry()
                self.move(
                    area.x() + max(0, (area.width() - self.width()) // 2),
                    area.y() + max(0, (area.height() - self.height()) // 2),
                )

    def closeEvent(self, event) -> None:
        event.ignore()
        self.screenModeRequested.emit()

    def shutdown(self) -> None:
        self.service.cancel()
        self._request_id = None
        self._busy = False
        self.hide()
