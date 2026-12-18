"""Frameless dark settings dialog: Ollama, model, languages, hotkey, appearance."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from PySide6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from .. import languages
from ..config import AppConfig, normalize_base_url
from ..providers.base import TranslationError
from ..providers.ollama import OllamaProvider, choose_auto_model
from ..system.hotkeys import HotkeyError, parse_hotkey
from .icons import app_icon, icon, logo_pixmap

logger = logging.getLogger(__name__)

SHADOW_MARGIN = 24
DIALOG_WIDTH = 632


def _target_button_label(code: str) -> str:
    if code == languages.AUTO:
        return "自动  ▾"
    return f"{languages.target_label(code)}  ▾"


def _target_menu_label(code: str) -> str:
    if code == languages.AUTO:
        return "自动（中文 → 英文 / 其他 → 简体中文）"
    return languages.target_label(code)


class _ProbeBridge(QObject):
    finished = Signal(int, object, str)


class SettingsDialog(QDialog):
    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = replace(config)
        self._result: AppConfig | None = None
        self._target_code = config.target_language
        if self._target_code not in languages.VALID_TARGET_CODES:
            self._target_code = languages.AUTO
        self._probe_started = False
        self._probe_id = 0
        self._models: list = []
        self._dragging = False
        self._drag_offset = QPoint()

        self.setObjectName("settingsDialog")
        self.setWindowTitle("TransOverlay 设置")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(DIALOG_WIDTH)

        self._probe = _ProbeBridge(self)
        self._probe.finished.connect(self._on_probe_finished)

        self._build_ui()
        self._sync_target_button()
        self._rebuild_model_menu()

    # ------------------------------------------------------------------- build
    def _icon_button(self, name: str, tooltip: str, color: str, object_name: str = "iconButton") -> QPushButton:
        button = QPushButton(self)
        button.setObjectName(object_name)
        button.setFixedSize(30, 30)
        button.setIcon(icon(name, color, 22))
        button.setIconSize(QSize(18, 18))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tooltip)
        return button

    def _field_label(self, text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("fieldLabel")
        return label

    def _help_label(self, text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("fieldHelp")
        label.setWordWrap(True)
        return label

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN, SHADOW_MARGIN)
        root.setSpacing(0)

        self.card = QFrame(self)
        self.card.setObjectName("settingsCard")
        root.addWidget(self.card)
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(36)
        shadow.setOffset(0, 12)
        shadow.setColor(QColor(0, 0, 0, 170))
        self.card.setGraphicsEffect(shadow)

        body = QVBoxLayout(self.card)
        body.setContentsMargins(28, 24, 28, 22)
        body.setSpacing(15)

        # ---- Header ---------------------------------------------------------
        self.header = QWidget(self.card)
        self.header.setCursor(Qt.CursorShape.SizeAllCursor)
        self.header.installEventFilter(self)
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        logo = QLabel(self.header)
        logo.setPixmap(logo_pixmap(38))
        logo.setFixedSize(38, 38)
        logo.setScaledContents(True)
        logo.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        title = QLabel("设置", self.header)
        title.setObjectName("dialogTitle")
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        subtitle = QLabel("TransOverlay · 屏幕翻译偏好", self.header)
        subtitle.setObjectName("dialogSubtitle")
        subtitle.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        titles.addWidget(title)
        titles.addWidget(subtitle)
        close_button = self._icon_button("close", "关闭（Esc）", "#A2B0C9")
        close_button.clicked.connect(self.reject)
        header.addWidget(logo)
        header.addLayout(titles)
        header.addStretch(1)
        header.addWidget(close_button)
        body.addWidget(self.header)

        # ---- Section: local model service -----------------------------------
        section_title = QLabel("本地模型服务", self.card)
        section_title.setObjectName("dialogSection")
        body.addWidget(section_title)

        service_frame = QFrame(self.card)
        service_frame.setObjectName("sectionCard")
        service_layout = QVBoxLayout(service_frame)
        service_layout.setContentsMargins(16, 14, 16, 14)
        service_layout.setSpacing(7)

        service_layout.addWidget(self._field_label("Ollama 服务地址", service_frame))
        self.base_url_edit = QLineEdit(service_frame)
        self.base_url_edit.setObjectName("baseUrlEdit")
        self.base_url_edit.setPlaceholderText("http://127.0.0.1:11434")
        self.base_url_edit.setText(self._config.base_url)
        self.base_url_edit.setClearButtonEnabled(True)
        self.base_url_edit.textEdited.connect(self._on_base_url_edited)
        service_layout.addWidget(self.base_url_edit)
        service_layout.addSpacing(3)

        service_layout.addWidget(self._field_label("模型", service_frame))
        model_row = QHBoxLayout()
        model_row.setContentsMargins(0, 0, 0, 0)
        model_row.setSpacing(8)
        self.model_edit = QLineEdit(service_frame)
        self.model_edit.setObjectName("modelEdit")
        self.model_edit.setPlaceholderText("留空 = 自动选择已安装的最佳模型")
        self.model_edit.setText(self._config.model)
        self.model_edit.setClearButtonEnabled(True)
        self.model_edit.textEdited.connect(self._on_model_edited)
        self.model_pick_button = QPushButton("已安装模型  ▾", service_frame)
        self.model_pick_button.setObjectName("pillButton")
        self.model_pick_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.model_pick_button.setMinimumHeight(34)
        self.model_pick_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.model_pick_button.setEnabled(False)
        self._model_menu = QMenu(self.model_pick_button)
        self.model_pick_button.setMenu(self._model_menu)
        model_row.addWidget(self.model_edit, 1)
        model_row.addWidget(self.model_pick_button)
        service_layout.addLayout(model_row)

        probe_row = QHBoxLayout()
        probe_row.setContentsMargins(0, 2, 0, 0)
        probe_row.setSpacing(8)
        self.probe_label = QLabel("尚未检测本地模型。", service_frame)
        self.probe_label.setObjectName("probeLabel")
        self.probe_label.setWordWrap(True)
        self.probe_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.refresh_button = QPushButton("重新检测", service_frame)
        self.refresh_button.setObjectName("linkButton")
        self.refresh_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_button.setAutoDefault(False)
        self.refresh_button.clicked.connect(self._refresh_models)
        probe_row.addWidget(self.probe_label, 1)
        probe_row.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignTop)
        service_layout.addLayout(probe_row)
        service_layout.addWidget(
            self._help_label(
                "推荐 qwen2.5:7b（约 4.7 GB）；显存较小时可选 qwen2.5:3b 或 qwen2.5:1.5b。"
                "未手动指定模型时，会自动优先选择更合适的已安装模型。",
                service_frame,
            )
        )
        body.addWidget(service_frame)

        # ---- Section: translation ------------------------------------------
        translation_title = QLabel("翻译与快捷键", self.card)
        translation_title.setObjectName("dialogSection")
        body.addWidget(translation_title)

        trans_frame = QFrame(self.card)
        trans_frame.setObjectName("sectionCard")
        trans_layout = QVBoxLayout(trans_frame)
        trans_layout.setContentsMargins(16, 14, 16, 14)
        trans_layout.setSpacing(7)

        trans_layout.addWidget(self._field_label("默认目标语言", trans_frame))
        self.target_button = QPushButton(trans_frame)
        self.target_button.setObjectName("pillButton")
        self.target_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.target_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.target_button.setMinimumHeight(32)
        self.target_button.setMinimumWidth(180)
        self.target_button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.target_menu = QMenu(self.target_button)
        self._target_actions: dict[str, object] = {}
        for target in languages.TARGETS:
            action = self.target_menu.addAction(_target_menu_label(target.code))
            action.setData(target.code)
            action.triggered.connect(
                lambda _checked=False, code=target.code: self._on_target_chosen(code)
            )
            self._target_actions[target.code] = action
        self.target_button.setMenu(self.target_menu)
        trans_layout.addWidget(self.target_button, 0, Qt.AlignmentFlag.AlignLeft)
        trans_layout.addWidget(
            self._help_label("自动：中文翻译为英文，其他语言翻译为简体中文。也可以手动指定目标语言。", trans_frame)
        )
        trans_layout.addSpacing(3)

        trans_layout.addWidget(self._field_label("显示 / 隐藏悬浮窗快捷键", trans_frame))
        self.hotkey_edit = QKeySequenceEdit(trans_frame)
        self.hotkey_edit.setObjectName("hotkeyEdit")
        self.hotkey_edit.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.hotkey_edit.setToolTip("点击后按下新的组合键，例如 Alt+Shift+T")
        try:
            self.hotkey_edit.setMaximumSequenceLength(1)
        except AttributeError:  # pragma: no cover - older Qt
            pass
        self.hotkey_edit.setKeySequence(
            QKeySequence.fromString(self._config.hotkey, QKeySequence.SequenceFormat.PortableText)
        )
        self.hotkey_edit.keySequenceChanged.connect(self._on_hotkey_changed)
        trans_layout.addWidget(self.hotkey_edit)
        trans_layout.addWidget(
            self._help_label(
                "按下该组合键显示或隐藏透明悬浮窗。快捷键必须包含 Ctrl、Alt、Shift 或 Win 中的至少一个。",
                trans_frame,
            )
        )
        trans_layout.addSpacing(3)

        trans_layout.addWidget(self._field_label("译文底色不透明度", trans_frame))
        opacity_row = QHBoxLayout()
        opacity_row.setContentsMargins(0, 0, 0, 0)
        opacity_row.setSpacing(10)
        self.opacity_slider = QSlider(Qt.Orientation.Horizontal, trans_frame)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setSingleStep(5)
        self.opacity_slider.setPageStep(10)
        self.opacity_slider.setValue(self._config.result_opacity)
        self.opacity_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self.opacity_slider.setToolTip("每个译文块背后的深色底的不透明度")
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self.opacity_value = QLabel(f"{self._config.result_opacity}%", trans_frame)
        self.opacity_value.setObjectName("fieldLabel")
        self.opacity_value.setMinimumWidth(44)
        self.opacity_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        opacity_row.addWidget(self.opacity_slider, 1)
        opacity_row.addWidget(self.opacity_value)
        trans_layout.addLayout(opacity_row)
        trans_layout.addWidget(
            self._help_label(
                "0% 完全透明，只显示译文文字；数值越高越能遮住背后的原文，建议 80%–100%。",
                trans_frame,
            )
        )
        body.addWidget(trans_frame)

        # ---- Error + buttons ------------------------------------------------
        self.error_label = QLabel("", self.card)
        self.error_label.setObjectName("dialogError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        body.addWidget(self.error_label)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消", self.card)
        self.cancel_button.setObjectName("secondaryButton")
        self.cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_button.setAutoDefault(False)
        self.cancel_button.setDefault(False)
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QPushButton("保存设置", self.card)
        self.save_button.setObjectName("primaryButton")
        self.save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_button.setAutoDefault(False)
        self.save_button.setDefault(False)
        self.save_button.setMinimumWidth(108)
        self.save_button.clicked.connect(self._try_save)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)
        body.addLayout(buttons)

    # ------------------------------------------------------------- target menu
    def _on_target_chosen(self, code: str) -> None:
        if code not in languages.VALID_TARGET_CODES:
            return
        self._target_code = code
        self._sync_target_button()

    def _sync_target_button(self) -> None:
        self.target_button.setText(_target_button_label(self._target_code))
        self.target_button.setToolTip(f"默认目标语言：{_target_menu_label(self._target_code)}")
        for code, action in self._target_actions.items():
            prefix = "✓  " if code == self._target_code else "    "
            action.setText(prefix + _target_menu_label(code))

    # ------------------------------------------------------------- model probe
    def _set_probe_status(self, text: str, kind: str) -> None:
        colors = {
            "ok": "#6FDDA9",
            "bad": "#FF9CA5",
            "warn": "#E6B268",
            "busy": "#8FAEFF",
            "idle": "#8796AF",
        }
        self.probe_label.setStyleSheet(f"color: {colors.get(kind, colors['idle'])};")
        self.probe_label.setText(text)

    def _rebuild_model_menu(self) -> None:
        self._model_menu.clear()
        if not self._models:
            action = self._model_menu.addAction("未检测到已安装的模型")
            action.setEnabled(False)
            return
        for model in sorted(self._models, key=lambda item: item.name.lower()):
            label = model.name + (f"   ·   {model.summary}" if model.summary else "")
            action = self._model_menu.addAction(label)
            action.setData(model.name)
            action.triggered.connect(
                lambda _checked=False, name=model.name: self.model_edit.setText(name)
            )

    def _on_base_url_edited(self, _text: str) -> None:
        self._hide_error()
        self._probe_id += 1  # invalidate a probe that may still be running
        self._models = []
        self._rebuild_model_menu()
        self.model_pick_button.setEnabled(False)
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("重新检测")
        self._set_probe_status("服务地址已修改，点击「重新检测」更新模型列表。", "idle")

    def _on_model_edited(self, _text: str) -> None:
        self._hide_error()

    def _on_hotkey_changed(self, _sequence) -> None:
        self._hide_error()

    def _on_opacity_changed(self, value: int) -> None:
        self.opacity_value.setText(f"{value}%")

    def _refresh_models(self) -> None:
        self._hide_error()
        try:
            base_url = normalize_base_url(self.base_url_edit.text())
        except ValueError as exc:
            self._set_probe_status(str(exc), "bad")
            return
        self._probe_id += 1
        probe_id = self._probe_id
        self._models = []
        self._rebuild_model_menu()
        self.model_pick_button.setEnabled(False)
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("检测中…")
        self._set_probe_status("正在连接本地 Ollama…", "busy")
        provider = OllamaProvider(base_url, self.model_edit.text().strip())
        threading.Thread(
            target=self._probe_worker,
            args=(probe_id, provider),
            name="TransOverlayProbe",
            daemon=True,
        ).start()

    def _probe_worker(self, probe_id: int, provider: OllamaProvider) -> None:
        try:
            models = provider.list_models()
        except TranslationError as exc:
            error = f"{exc.message} {exc.hint}".strip()
        except Exception:
            logger.exception("Unexpected model probe failure")
            error = "检测模型时发生意外错误，请重试。"
        else:
            error = ""
        try:
            self._probe.finished.emit(probe_id, models if not error else [], error)
        except RuntimeError:
            # The dialog was destroyed while the daemon thread was finishing.
            pass

    def _on_probe_finished(self, probe_id: int, models, error: str) -> None:
        if probe_id != self._probe_id:
            return
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("重新检测")
        if error:
            self._models = []
            self._rebuild_model_menu()
            self.model_pick_button.setEnabled(False)
            self._set_probe_status(error, "bad")
            return
        self._models = list(models)
        self._rebuild_model_menu()
        self.model_pick_button.setEnabled(bool(self._models))
        if self._models:
            best = choose_auto_model(self._models)
            self._set_probe_status(
                f"已连接 Ollama · 发现 {len(self._models)} 个模型 · 自动优先：{best.name}",
                "ok",
            )
        else:
            self._set_probe_status(
                "已连接 Ollama，但还没有模型。请先在终端运行：ollama pull qwen2.5:7b", "warn"
            )

    # ------------------------------------------------------------ validation/save
    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()
        self.layout().activate()
        self.adjustSize()

    def _hide_error(self) -> None:
        if not self.error_label.isHidden():
            self.error_label.hide()
            self.layout().activate()
            self.adjustSize()

    def _try_save(self) -> None:
        self._hide_error()
        try:
            base_url = normalize_base_url(self.base_url_edit.text())
        except ValueError as exc:
            self._show_error(str(exc))
            self.base_url_edit.setFocus()
            return
        raw_hotkey = self.hotkey_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        try:
            hotkey = parse_hotkey(raw_hotkey)
        except HotkeyError as exc:
            self._show_error(f"快捷键无效：{exc}")
            self.hotkey_edit.setFocus()
            return
        model = self.model_edit.text().strip()
        if len(model) > 200:
            self._show_error("模型名称过长，请控制在 200 个字符以内。")
            self.model_edit.setFocus()
            return
        self._result = replace(
            self._config,
            base_url=base_url,
            model=model,
            target_language=self._target_code,
            hotkey=hotkey.text,
            result_opacity=self.opacity_slider.value(),
        )
        self.accept()

    def result_config(self) -> AppConfig | None:
        return self._result

    # ----------------------------------------------------------------- events
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._probe_started:
            self._probe_started = True
            QTimer.singleShot(0, self._refresh_models)
        self.adjustSize()
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            x = available.x() + max(0, (available.width() - self.width()) // 2)
            y = available.y() + max(0, (available.height() - self.height()) // 2)
            self.move(x, y)
        QTimer.singleShot(0, self.model_edit.setFocus)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.header:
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
