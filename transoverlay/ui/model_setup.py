"""Guided setup for a missing Ollama, a missing model, or a remote API key."""

from __future__ import annotations

import logging
import threading
from dataclasses import replace

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from .. import __version__
from ..config import AppConfig
from ..providers.base import ModelInfo, TranslationCancelled, TranslationError
from ..providers.ollama import OllamaProvider
from ..providers.openai_compat import (
    REMOTE_PRESETS,
    OpenAICompatibleProvider,
    normalize_remote_base_url,
)
from ..system.ollama_setup import (
    OLLAMA_DOWNLOAD_URL,
    find_ollama_executable,
    start_ollama_service,
)
from .icons import app_icon

logger = logging.getLogger(__name__)

RECOMMENDED_MODELS = (
    ("qwen2.5:0.5b", "约 0.4 GB · 最轻量，下载快，质量一般"),
    ("qwen2.5:3b", "约 2 GB · 速度与质量的平衡（推荐）"),
    ("qwen2.5:7b", "约 4.7 GB · 质量更好，需要更多内存和时间"),
)


class _Bridge(QObject):
    probeFinished = Signal(int, object, str, str)  # id, models, message, code
    downloadProgress = Signal(int, object)
    downloadFinished = Signal(int, str)
    downloadFailed = Signal(int, str, str)
    downloadCancelled = Signal(int)
    remoteProbeFinished = Signal(int, object, str)


class ModelSetupDialog(QDialog):
    def __init__(
        self,
        config: AppConfig,
        api_key: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = replace(config)
        self._api_key = (api_key or "").strip()
        self._result: AppConfig | None = None
        self._result_api_key = self._api_key
        self._models: list[ModelInfo] = []
        self._probe_id = 0
        self._download_id = 0
        self._remote_probe_id = 0
        self._cancel_event: threading.Event | None = None
        self._ollama_exe = find_ollama_executable()
        self._probe_started = False
        self._bridge = _Bridge(self)
        self._bridge.probeFinished.connect(self._on_probe_finished)
        self._bridge.downloadProgress.connect(self._on_download_progress)
        self._bridge.downloadFinished.connect(self._on_download_finished)
        self._bridge.downloadFailed.connect(self._on_download_failed)
        self._bridge.downloadCancelled.connect(self._on_download_cancelled)
        self._bridge.remoteProbeFinished.connect(self._on_remote_probe_finished)
        self.setWindowTitle(f"模型设置向导 · TransOverlay {__version__}")
        self.setWindowIcon(app_icon())
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setModal(True)
        self.setMinimumWidth(650)
        self.setStyleSheet(_STYLE)
        self._build_ui()
        if self._config.backend == "openai":
            self._show_remote()

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(12)
        self.title = QLabel("让翻译正常工作", self)
        self.title.setObjectName("wizardTitle")
        self.subtitle = QLabel(
            "只需要一次设置：先准备一个本地模型，或者改用你的远程 API 密钥。", self
        )
        self.subtitle.setObjectName("wizardSubtitle")
        self.subtitle.setWordWrap(True)
        root.addWidget(self.title)
        root.addWidget(self.subtitle)

        # ---- local Ollama panel ------------------------------------------
        self.ollama_panel = QFrame(self)
        self.ollama_panel.setObjectName("wizardPanel")
        local = QVBoxLayout(self.ollama_panel)
        local.setContentsMargins(16, 14, 16, 14)
        local.setSpacing(8)
        label = QLabel("使用本机 Ollama", self.ollama_panel)
        label.setObjectName("wizardSection")
        local.addWidget(label)
        self.ollama_status = QLabel("正在检查本机 Ollama…", self.ollama_panel)
        self.ollama_status.setObjectName("wizardStatus")
        self.ollama_status.setWordWrap(True)
        local.addWidget(self.ollama_status)
        self.ollama_detail = QLabel("", self.ollama_panel)
        self.ollama_detail.setObjectName("wizardHelp")
        self.ollama_detail.setWordWrap(True)
        local.addWidget(self.ollama_detail)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.download_ollama_button = QPushButton("打开 Ollama 官方下载页", self.ollama_panel)
        self.download_ollama_button.setObjectName("wizardPrimary")
        self.download_ollama_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.download_ollama_button.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(OLLAMA_DOWNLOAD_URL))
        )
        self.start_ollama_button = QPushButton("启动 Ollama", self.ollama_panel)
        self.start_ollama_button.setObjectName("wizardPrimary")
        self.start_ollama_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_ollama_button.clicked.connect(self._start_ollama)
        self.recheck_button = QPushButton("重新检测", self.ollama_panel)
        self.recheck_button.setObjectName("wizardSecondary")
        self.recheck_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recheck_button.clicked.connect(self._start_probe)
        actions.addWidget(self.download_ollama_button)
        actions.addWidget(self.start_ollama_button)
        actions.addWidget(self.recheck_button)
        actions.addStretch(1)
        local.addLayout(actions)
        self.model_row = QHBoxLayout()
        self.model_row.setSpacing(8)
        self.model_combo = QComboBox(self.ollama_panel)
        for name, description in RECOMMENDED_MODELS:
            self.model_combo.addItem(f"{name}    {description}", name)
        if self._config.model and self.model_combo.findData(self._config.model) < 0:
            self.model_combo.insertItem(
                0, f"{self._config.model}    当前设置中指定的模型", self._config.model
            )
        self.model_combo.setCurrentIndex(
            max(0, self.model_combo.findData(self._config.model or "qwen2.5:3b"))
        )
        self.pull_button = QPushButton("下载所选模型", self.ollama_panel)
        self.pull_button.setObjectName("wizardPrimary")
        self.pull_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pull_button.clicked.connect(self._start_download)
        self.model_row.addWidget(self.model_combo, 1)
        self.model_row.addWidget(self.pull_button)
        local.addLayout(self.model_row)
        self.progress = QProgressBar(self.ollama_panel)
        self.progress.setRange(0, 1000)
        self.progress.setTextVisible(False)
        self.progress.hide()
        local.addWidget(self.progress)
        self.download_label = QLabel("", self.ollama_panel)
        self.download_label.setObjectName("wizardStatus")
        self.download_label.setWordWrap(True)
        self.download_label.hide()
        local.addWidget(self.download_label)
        self.cancel_download_button = QPushButton("取消下载", self.ollama_panel)
        self.cancel_download_button.setObjectName("wizardSecondary")
        self.cancel_download_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancel_download_button.clicked.connect(self._cancel_download)
        self.cancel_download_button.hide()
        local.addWidget(self.cancel_download_button, 0, Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self.ollama_panel)

        self.remote_switch_button = QPushButton("无法安装或不想下载模型？改用远程 API…", self)
        self.remote_switch_button.setObjectName("wizardLink")
        self.remote_switch_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remote_switch_button.clicked.connect(self._show_remote)
        root.addWidget(self.remote_switch_button, 0, Qt.AlignmentFlag.AlignLeft)

        # ---- remote API panel --------------------------------------------
        self.remote_panel = QFrame(self)
        self.remote_panel.setObjectName("wizardPanel")
        remote = QVBoxLayout(self.remote_panel)
        remote.setContentsMargins(16, 14, 16, 14)
        remote.setSpacing(8)
        remote_title = QLabel("使用远程 API（OpenAI 兼容）", self.remote_panel)
        remote_title.setObjectName("wizardSection")
        remote.addWidget(remote_title)
        preset_row = QHBoxLayout()
        preset_label = QLabel("预设", self.remote_panel)
        preset_label.setObjectName("wizardHelp")
        self.preset_combo = QComboBox(self.remote_panel)
        for key, (label_text, _, _) in REMOTE_PRESETS.items():
            self.preset_combo.addItem(label_text, key)
        preset_row.addWidget(preset_label)
        preset_row.addWidget(self.preset_combo, 1)
        remote.addLayout(preset_row)
        self.remote_base_edit = QLineEdit(self.remote_panel)
        self.remote_base_edit.setPlaceholderText("API Base URL，例如 https://api.deepseek.com/v1")
        self.remote_model_edit = QLineEdit(self.remote_panel)
        self.remote_model_edit.setPlaceholderText("模型名，例如 deepseek-chat")
        self.remote_key_edit = QLineEdit(self.remote_panel)
        self.remote_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.remote_key_edit.setPlaceholderText("API Key（仅保存在本机，使用 Windows DPAPI 加密）")
        for text, edit in (
            ("API Base URL", self.remote_base_edit),
            ("模型名称", self.remote_model_edit),
            ("API Key", self.remote_key_edit),
        ):
            remote.addWidget(QLabel(text, self.remote_panel))
            remote.addWidget(edit)
        privacy = QLabel(
            "使用远程 API 时，需要翻译的原文会发送到你填写的服务商，不再只在本机处理。"
            "API Key 不会写入 config.json 或日志，只会用当前 Windows 用户的 DPAPI 加密保存。",
            self.remote_panel,
        )
        privacy.setObjectName("wizardHelp")
        privacy.setWordWrap(True)
        remote.addWidget(privacy)
        remote_actions = QHBoxLayout()
        self.use_ollama_button = QPushButton("改用本地 Ollama", self.remote_panel)
        self.use_ollama_button.setObjectName("wizardSecondary")
        self.use_ollama_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.use_ollama_button.clicked.connect(self._show_ollama)
        self.remote_test_button = QPushButton("测试连接并保存", self.remote_panel)
        self.remote_test_button.setObjectName("wizardPrimary")
        self.remote_test_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.remote_test_button.clicked.connect(self._test_remote)
        remote_actions.addWidget(self.use_ollama_button)
        remote_actions.addStretch(1)
        remote_actions.addWidget(self.remote_test_button)
        remote.addLayout(remote_actions)
        self.remote_status = QLabel("", self.remote_panel)
        self.remote_status.setObjectName("wizardStatus")
        self.remote_status.setWordWrap(True)
        remote.addWidget(self.remote_status)
        self.remote_panel.hide()
        root.addWidget(self.remote_panel)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.close_button = QPushButton("暂时关闭", self)
        self.close_button.setObjectName("wizardSecondary")
        self.close_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.close_button.clicked.connect(self.reject)
        self.finish_button = QPushButton("完成，开始使用", self)
        self.finish_button.setObjectName("wizardPrimary")
        self.finish_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.finish_button.clicked.connect(self._accept_ollama)
        self.finish_button.hide()
        bottom.addWidget(self.close_button)
        bottom.addWidget(self.finish_button)
        root.addLayout(bottom)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        self._on_preset_changed()

    # --------------------------------------------------------- local Ollama
    def _start_probe(self) -> None:
        self._probe_id += 1
        probe_id = self._probe_id
        self._ollama_exe = find_ollama_executable()
        self._set_ollama_status("正在连接本机 Ollama…", "busy")
        self.recheck_button.setEnabled(False)
        self.start_ollama_button.setEnabled(False)
        self.pull_button.setEnabled(False)
        provider = OllamaProvider(self._config.base_url, self._config.model)

        def work() -> None:
            models: list[ModelInfo] = []
            message = ""
            code = ""
            try:
                models = provider.list_models()
            except TranslationError as exc:
                message, code = exc.message, exc.code
            except Exception:
                logger.exception("Unexpected model probe failure")
                message = "检查模型时发生意外错误。"
            try:
                self._bridge.probeFinished.emit(probe_id, models, message, code)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="TransOverlayModelProbe", daemon=True).start()

    def _set_ollama_status(self, text: str, kind: str = "info") -> None:
        colors = {"ok": "#6fdda9", "busy": "#8faeff", "error": "#ff9ca5", "info": "#cfe0ff"}
        self.ollama_status.setStyleSheet(f"color: {colors.get(kind, colors['info'])};")
        self.ollama_status.setText(text)

    def _on_probe_finished(self, probe_id: int, models, message: str, code: str) -> None:
        if probe_id != self._probe_id:
            return
        self.recheck_button.setEnabled(True)
        self.start_ollama_button.setEnabled(self._ollama_exe is not None)
        self.download_ollama_button.setVisible(self._ollama_exe is None)
        self.start_ollama_button.setVisible(self._ollama_exe is not None)
        if message:
            self._models = []
            unreachable = code == "service_unreachable" or "无法连接" in message or "连接超时" in message
            if unreachable and self._ollama_exe is not None:
                self._set_ollama_status("已经安装 Ollama，但本地服务还没有启动。", "info")
                self.ollama_detail.setText(
                    "点击「启动 Ollama」后稍等几秒，程序会自动重新检测。"
                    "如果仍无法连接，请在开始菜单手动打开 Ollama。"
                )
            elif unreachable:
                self._set_ollama_status("这台电脑上还没有检测到 Ollama。", "info")
                self.ollama_detail.setText(
                    "Ollama 是免费的本机模型运行工具，安装后模型数据不会离开这台电脑。\n"
                    "1. 点击下方按钮打开官方下载页并安装；\n"
                    "2. 启动 Ollama；\n"
                    "3. 回到这里点击「重新检测」。"
                )
            else:
                self._set_ollama_status(message, "error")
                self.ollama_detail.setText(
                    "请确认 Ollama 正在运行，并检查设置中的服务地址。"
                    "也可以点击右侧「改用远程 API」。"
                )
            self.model_row_widgets_visible(False)
            self.finish_button.hide()
            return
        self._models = list(models or [])
        if self._models:
            required = self._config.model.strip()
            has_required = not required or any(
                m.name == required
                or m.name == required + ":latest"
                or m.name.split(":", 1)[0] == required
                for m in self._models
            )
            if not has_required:
                self._set_ollama_status(
                    f"Ollama 已连接，但设置中指定的模型 {required} 还没有下载。", "info"
                )
                self.ollama_detail.setText(
                    "已安装其他模型，但当前设置要求使用上面这个模型。"
                    "点击「下载所选模型」下载它，或直接把模型框改成已安装的模型。"
                )
                self.model_row_widgets_visible(True)
                self.pull_button.setEnabled(True)
                self.finish_button.hide()
                self.adjustSize()
                return
            self._set_ollama_status(
                f"已连接 Ollama，发现 {len(self._models)} 个模型，可以正常翻译。", "ok"
            )
            self.ollama_detail.setText("也可以继续下载一个推荐的翻译模型。")
            self.model_row_widgets_visible(True)
            self.pull_button.setEnabled(True)
            self.finish_button.show()
        else:
            self._set_ollama_status(
                "Ollama 已连接，但还没有可用的翻译模型。", "info"
            )
            self.ollama_detail.setText(
                "模型需要从网上下载到本机。一般选 qwen2.5:3b（约 2 GB）即可；"
                "内存较小可选 qwen2.5:0.5b，内存充足可选 qwen2.5:7b。"
                "下载过程可以在本窗口看到进度。"
            )
            self.model_row_widgets_visible(True)
            self.pull_button.setEnabled(True)
            self.finish_button.hide()
        self.adjustSize()

    def model_row_widgets_visible(self, visible: bool) -> None:
        self.model_combo.setVisible(visible)
        self.pull_button.setVisible(visible)

    def _start_ollama(self) -> None:
        if not start_ollama_service(self._ollama_exe):
            self._set_ollama_status("无法自动启动 Ollama，请从开始菜单手动打开它。", "error")
            return
        self._set_ollama_status("正在启动 Ollama，请稍候…", "busy")
        self.start_ollama_button.setEnabled(False)
        QTimer.singleShot(1800, self._start_probe)

    # ------------------------------------------------------------ downloading
    def _start_download(self) -> None:
        model = str(self.model_combo.currentData() or self.model_combo.currentText()).strip()
        if not model:
            return
        self._download_id += 1
        download_id = self._download_id
        self._cancel_event = threading.Event()
        self.pull_button.setEnabled(False)
        self.model_combo.setEnabled(False)
        self.remote_switch_button.setEnabled(False)
        self.close_button.setEnabled(False)
        self.finish_button.hide()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.show()
        self.download_label.setText(f"正在准备下载 {model}…")
        self.download_label.show()
        self.cancel_download_button.show()
        provider = OllamaProvider(self._config.base_url, self._config.model)
        cancel = self._cancel_event

        def work() -> None:
            try:
                provider.pull_model(
                    model,
                    cancel,
                    lambda info: self._bridge.downloadProgress.emit(download_id, info),
                )
            except TranslationCancelled:
                self._bridge.downloadCancelled.emit(download_id)
            except TranslationError as exc:
                self._bridge.downloadFailed.emit(download_id, exc.message, exc.hint)
            except Exception:
                logger.exception("Unexpected model download failure")
                self._bridge.downloadFailed.emit(download_id, "下载模型时发生意外错误", "请稍后重试。")
            else:
                self._bridge.downloadFinished.emit(download_id, model)

        threading.Thread(target=work, name="TransOverlayModelPull", daemon=True).start()

    def _on_download_progress(self, download_id: int, info) -> None:
        if download_id != self._download_id or not isinstance(info, dict):
            return
        status = str(info.get("status") or "")
        total = info.get("total")
        completed = info.get("completed")
        if isinstance(total, (int, float)) and total > 0 and isinstance(completed, (int, float)):
            fraction = max(0.0, min(1.0, float(completed) / float(total)))
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(fraction * 1000))
            done_gb = float(completed) / 1e9
            total_gb = float(total) / 1e9
            self.download_label.setText(
                f"正在下载模型：{done_gb:.2f} / {total_gb:.2f} GB（{int(fraction * 100)}%）"
            )
        elif status and status not in ("pulling manifest", "pulling"):
            readable = {
                "verifying sha256 digest": "正在校验下载内容…",
                "writing manifest": "正在写入模型清单…",
                "success": "下载完成",
            }.get(status, status)
            if status in ("verifying sha256 digest", "writing manifest", "success"):
                self.progress.setRange(0, 1000)
                self.progress.setValue(1000)
            self.download_label.setText(readable)

    def _finish_download_ui(self) -> None:
        self.pull_button.setEnabled(True)
        self.model_combo.setEnabled(True)
        self.remote_switch_button.setEnabled(True)
        self.close_button.setEnabled(True)
        self.cancel_download_button.hide()
        self._cancel_event = None

    def _on_download_finished(self, download_id: int, model: str) -> None:
        if download_id != self._download_id:
            return
        self._finish_download_ui()
        self.progress.setRange(0, 1000)
        self.progress.setValue(1000)
        self.download_label.setText(
            f"✓ {model} 下载完成，可以开始翻译了。若想换用别的模型，也可以继续下载。"
        )
        self._models.append(ModelInfo(name=model))
        self._config = replace(self._config, backend="ollama", model=model)
        self.finish_button.show()
        self.adjustSize()

    def _on_download_failed(self, download_id: int, message: str, hint: str) -> None:
        if download_id != self._download_id:
            return
        self._finish_download_ui()
        self.progress.hide()
        self.download_label.setText(f"{message}：{hint}" if hint else message)
        self.adjustSize()

    def _on_download_cancelled(self, download_id: int) -> None:
        if download_id != self._download_id:
            return
        self._finish_download_ui()
        self.progress.hide()
        self.download_label.setText("已取消下载。")

    def _cancel_download(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self.cancel_download_button.setEnabled(False)
            self.download_label.setText("正在取消下载…")

    # -------------------------------------------------------------- remote
    def _show_remote(self) -> None:
        self.ollama_panel.hide()
        self.remote_switch_button.hide()
        self.finish_button.hide()
        self.remote_panel.show()
        self.remote_base_edit.setText(self._config.remote_base_url)
        self.remote_model_edit.setText(self._config.remote_model)
        self.remote_key_edit.setText(self._api_key)
        preset = "deepseek"
        for key, (_, base, model) in REMOTE_PRESETS.items():
            if base and base == self._config.remote_base_url and model == self._config.remote_model:
                preset = key
                break
        else:
            preset = "custom"
        self.preset_combo.setCurrentIndex(max(0, self.preset_combo.findData(preset)))
        self.remote_status.setText("")
        self.title.setText("使用远程 API 翻译")
        self.subtitle.setText(
            "不想安装 Ollama 或下载模型？填写一个 OpenAI 兼容服务的 API Key 即可。"
        )
        self.adjustSize()

    def _show_ollama(self) -> None:
        self.remote_panel.hide()
        self.ollama_panel.show()
        self.remote_switch_button.show()
        self.title.setText("让翻译正常工作")
        self.subtitle.setText("只需要一次设置：先准备一个本地模型，或者改用你的远程 API 密钥。")
        self.adjustSize()
        self._probe_started = True
        self._start_probe()

    def _on_preset_changed(self, *_args) -> None:
        key = self.preset_combo.currentData()
        if key not in REMOTE_PRESETS or key == "custom":
            return
        _, base, model = REMOTE_PRESETS[key]
        self.remote_base_edit.setText(base)
        self.remote_model_edit.setText(model)

    def _test_remote(self) -> None:
        try:
            base = normalize_remote_base_url(self.remote_base_edit.text())
        except ValueError as exc:
            self._set_remote_status(str(exc), error=True)
            return
        model = self.remote_model_edit.text().strip()
        key = self.remote_key_edit.text().strip()
        if not model:
            self._set_remote_status("请填写模型名称，例如 deepseek-chat。", error=True)
            return
        if not key:
            self._set_remote_status("请填写 API Key。", error=True)
            return
        self._remote_probe_id += 1
        probe_id = self._remote_probe_id
        self.remote_test_button.setEnabled(False)
        self.use_ollama_button.setEnabled(False)
        self._set_remote_status("正在测试远程 API…", error=False)
        provider = OpenAICompatibleProvider(base, key, model)

        def work() -> None:
            message = ""
            try:
                models = provider.list_models()
            except TranslationError as exc:
                message = f"{exc.message}：{exc.hint}" if exc.hint else exc.message
                models = []
            except Exception:
                logger.exception("Unexpected remote model probe failure")
                message = "测试远程 API 时发生意外错误。"
                models = []
            try:
                self._bridge.remoteProbeFinished.emit(probe_id, (base, model, key, models), message)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="TransOverlayRemoteProbe", daemon=True).start()

    def _on_remote_probe_finished(self, probe_id: int, result, message: str) -> None:
        if probe_id != self._remote_probe_id:
            return
        self.remote_test_button.setEnabled(True)
        self.use_ollama_button.setEnabled(True)
        if message:
            self._set_remote_status(message, error=True)
            return
        base, model, key, _models = result
        self._result = replace(
            self._config, backend="openai", remote_base_url=base, remote_model=model
        )
        self._result_api_key = key
        self.accept()

    def _set_remote_status(self, text: str, error: bool) -> None:
        self.remote_status.setStyleSheet(
            "color: #ff9ca5;" if error else "color: #8faeff;"
        )
        self.remote_status.setText(text)
        self.adjustSize()

    # -------------------------------------------------------------- lifecycle
    def _accept_ollama(self) -> None:
        if not self._models:
            return
        self._result = replace(self._config, backend="ollama")
        self._result_api_key = self._api_key
        self.accept()

    def result_config(self) -> AppConfig | None:
        return self._result

    def result_api_key(self) -> str:
        return self._result_api_key

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._probe_started and self._config.backend != "openai":
            self._probe_started = True
            QTimer.singleShot(0, self._start_probe)
        self.adjustSize()

    def reject(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        self._probe_id += 1
        self._remote_probe_id += 1
        super().reject()

    def closeEvent(self, event) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
        super().closeEvent(event)


_STYLE = """
QDialog { background: #0d1422; color: #e7eefc; font-size: 13px; }
QLabel#wizardTitle { font-size: 21px; font-weight: 700; color: #f4f7ff; }
QLabel#wizardSubtitle { color: #8fa1bf; }
QLabel#wizardSection { font-size: 15px; font-weight: 600; color: #e7eefc; }
QLabel#wizardStatus { font-size: 14px; color: #cfe0ff; }
QLabel#wizardHelp { color: #93a5c2; }
QFrame#wizardPanel { background: #131c2e; border: 1px solid #273651; border-radius: 12px; }
QLineEdit, QComboBox {
    background: #0c1320; color: #e7eefc; border: 1px solid #2b3b58;
    border-radius: 8px; padding: 7px 9px; min-height: 22px;
}
QComboBox QAbstractItemView { background: #131c2e; color: #e7eefc; selection-background-color: #33466d; }
QPushButton#wizardPrimary { background: #5b6cff; color: white; border: 0; border-radius: 8px; padding: 8px 14px; font-weight: 600; }
QPushButton#wizardPrimary:disabled { background: #354063; color: #94a0b8; }
QPushButton#wizardSecondary { background: #1c2940; color: #dbe7ff; border: 1px solid #334665; border-radius: 8px; padding: 8px 14px; }
QPushButton#wizardLink { background: transparent; color: #8fb4ff; border: 0; text-align: left; padding: 3px 0; }
QProgressBar { background: #0c1320; border: 1px solid #2b3b58; border-radius: 6px; height: 10px; }
QProgressBar::chunk { background: #5b6cff; border-radius: 5px; }
"""
