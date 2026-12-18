"""Application entry point: tray, single instance, hotkey and orchestration."""

from __future__ import annotations

import argparse
import ctypes
import getpass
import hashlib
import json
import logging
import logging.handlers
import os
import sys

from PySide6.QtCore import QIODevice, QObject, QTimer
from PySide6.QtGui import QClipboard, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon

from . import APP_NAME, __version__, paths
from .config import AppConfig, ConfigStore
from .providers.ollama import OllamaProvider
from .system.capture import SelectionCapture
from .system.hotkeys import HotkeyError, HotkeyListener
from .textproc import clean_captured_text
from .ui.icons import app_icon
from .ui.overlay import TranslationOverlay
from .ui.settings import SettingsDialog
from .ui.theme import apply_theme
from .workers import TranslationService

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------- logging
def setup_logging() -> None:
    package_logger = logging.getLogger("transoverlay")
    if package_logger.handlers:
        return
    package_logger.setLevel(logging.INFO)
    package_logger.propagate = False
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        directory = paths.log_dir()
        directory.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            directory / "transoverlay.log",
            maxBytes=512 * 1024,
            backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        package_logger.addHandler(handler)
    except OSError:
        # Very locked-down machines: keep running, just log warnings to stderr.
        if sys.stderr is not None:
            handler = logging.StreamHandler()
            handler.setFormatter(formatter)
            package_logger.addHandler(handler)


# -------------------------------------------------------------- single instance
def instance_name() -> str:
    override = os.environ.get("TRANSOVERLAY_INSTANCE")
    if override:
        return override
    user = os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser()
    digest = hashlib.sha1(user.encode("utf-8", "replace")).hexdigest()[:8]
    return f"TransOverlay-{digest}-v1"


def notify_existing_instance(name: str, text: str | None) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(name, QIODevice.OpenModeFlag.WriteOnly)
    if not socket.waitForConnected(350):
        return False
    payload = json.dumps(
        {"action": "translate" if text else "show", "text": text or ""},
        ensure_ascii=False,
    ).encode("utf-8") + b"\n"
    socket.write(payload)
    socket.flush()
    socket.waitForBytesWritten(700)
    socket.disconnectFromServer()
    return True


class ApplicationController(QObject):
    """Wires the overlay, global hotkey, capture flow, tray and settings."""

    def __init__(
        self,
        app: QApplication,
        store: ConfigStore,
        config: AppConfig,
        service: TranslationService,
        overlay: TranslationOverlay,
        listener: HotkeyListener,
        capture: SelectionCapture,
    ) -> None:
        super().__init__()
        self.app = app
        self.store = store
        self.config = config
        self.service = service
        self.overlay = overlay
        self.listener = listener
        self.capture = capture
        self.tray: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self.server: QLocalServer | None = None
        self._shutdown_done = False

        overlay.configChanged.connect(self._on_overlay_config_changed)
        overlay.settingsRequested.connect(self.open_settings)
        overlay.dismissed.connect(self._on_overlay_dismissed)
        listener.hotkeyPressed.connect(self.on_hotkey)
        capture.captured.connect(self._on_captured)
        capture.failed.connect(self._on_capture_failed)
        app.aboutToQuit.connect(self.shutdown)

    # ------------------------------------------------------------------- tray
    def create_tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.info("System tray is not available")
            return None
        tray = QSystemTrayIcon(app_icon(), self.app)
        menu = QMenu()
        open_action = menu.addAction("打开翻译窗口")
        open_action.triggered.connect(self.open_manual)
        clipboard_action = menu.addAction("翻译剪贴板")
        clipboard_action.triggered.connect(self.translate_clipboard)
        menu.addSeparator()
        settings_action = menu.addAction("设置…")
        settings_action.triggered.connect(self.open_settings)
        quit_action = menu.addAction("退出 TransOverlay")
        quit_action.triggered.connect(self.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray
        self.tray_menu = menu
        self._update_tray_tooltip()
        return tray

    def _update_tray_tooltip(self) -> None:
        if self.tray is not None:
            self.tray.setToolTip(
                f"TransOverlay · 本地 AI 翻译\n{self.config.hotkey} · 划选翻译"
            )

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_manual()

    def show_tray_message(self, title: str, message: str, msecs: int = 4500) -> None:
        if self.tray is not None:
            self.tray.showMessage(title, message, app_icon(), msecs)

    # ------------------------------------------------------------- user actions
    def on_hotkey(self) -> None:
        # Hotkey while the overlay itself has focus acts as a close toggle;
        # otherwise capture a selection from the foreground application.
        if self.overlay.isVisible() and self.overlay.isActiveWindow():
            self.overlay.dismiss()
            return
        self.capture.start(self.config.restore_clipboard)

    def _on_captured(self, text: str) -> None:
        self.overlay.show_for_text(text)

    def _on_capture_failed(self) -> None:
        self.overlay.show_capture_failed(
            "未获取到选中文本。请先选中文字再按快捷键，或直接在这里粘贴 / 输入。"
        )

    def open_manual(self) -> None:
        self.capture.cancel()
        self.overlay.show_manual()

    def translate_clipboard(self) -> None:
        self.capture.cancel()
        app = QGuiApplication.instance()
        text = ""
        if app is not None:
            try:
                text = clean_captured_text(app.clipboard().text(QClipboard.Mode.Clipboard))
            except Exception:
                logger.exception("Could not read clipboard from tray action")
        if text:
            self.overlay.show_for_text(text)
        else:
            self.overlay.show_manual("剪贴板中没有文本，请直接输入或粘贴要翻译的内容。")

    # ---------------------------------------------------------------- settings
    def open_settings(self) -> None:
        self.capture.cancel()
        dialog = SettingsDialog(self.config)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        new_config = dialog.result_config()
        dialog.deleteLater()
        if accepted and new_config is not None:
            self._apply_settings(new_config)

    def _apply_settings(self, new_config: AppConfig) -> None:
        old = self.config
        hotkey_warning = ""
        if new_config.hotkey != old.hotkey:
            try:
                self.listener.start(new_config.hotkey)
            except HotkeyError as exc:
                hotkey_warning = str(exc)
                logger.warning("Could not register new hotkey: %s", exc)
                new_config.hotkey = old.hotkey
                try:
                    self.listener.start(old.hotkey)
                except HotkeyError:
                    logger.exception("Could not restore previous hotkey")
        if hotkey_warning:
            QMessageBox.warning(
                None,
                "快捷键注册失败",
                f"{hotkey_warning}\n\n已保留原快捷键：{new_config.hotkey}",
            )

        translation_changed = (
            new_config.target_language != old.target_language
            or new_config.base_url != old.base_url
            or new_config.model != old.model
        )
        if translation_changed:
            self.overlay.cancel_translation(reset_ui=True)
            self.service.set_provider(OllamaProvider(new_config.base_url, new_config.model))
        self.config = new_config
        self.overlay.apply_config(new_config)
        self._save_config(show_error=True)
        self._update_tray_tooltip()
        if translation_changed and self.overlay.isVisible() and self.overlay.has_source():
            self.overlay.retranslate_current(force=True)

    def _on_overlay_config_changed(self) -> None:
        self._save_config(show_error=False)

    def _save_config(self, show_error: bool) -> None:
        try:
            self.store.save(self.config)
        except OSError as exc:
            logger.exception("Could not save config")
            if show_error:
                QMessageBox.warning(
                    None,
                    "无法保存设置",
                    f"设置已在本次运行中生效，但写入配置文件失败：\n{self.store.path}\n\n{exc}",
                )
            else:
                self.show_tray_message("TransOverlay", "无法保存设置，请检查配置目录的写入权限。")

    # ------------------------------------------------------ single-instance IPC
    def attach_server(self, server: QLocalServer | None) -> None:
        self.server = server
        if server is not None:
            server.newConnection.connect(self._on_instance_connection)

    def _on_instance_connection(self) -> None:
        if self.server is None:
            return
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            if socket is None:
                continue
            try:
                if socket.waitForReadyRead(300) or socket.bytesAvailable() > 0:
                    raw = bytes(socket.readAll()).decode("utf-8", "replace").strip()
                    if raw:
                        self._handle_instance_message(json.loads(raw.splitlines()[0]))
            except Exception:
                logger.warning("Ignoring malformed instance message", exc_info=True)
            finally:
                socket.disconnectFromServer()
                socket.deleteLater()

    def _handle_instance_message(self, payload: dict) -> None:
        self.capture.cancel()
        text = payload.get("text") if isinstance(payload, dict) else ""
        if isinstance(text, str) and text.strip():
            self.overlay.show_for_text(text)
        else:
            self.overlay.show_manual()

    # -------------------------------------------------------------------- exit
    def _on_overlay_dismissed(self) -> None:
        if self.tray is None:
            self.quit()

    def quit(self) -> None:
        self.shutdown()
        self.app.quit()

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        try:
            self.listener.stop()
        except Exception:
            logger.exception("Error while stopping hotkey listener")
        try:
            self.capture.cancel()
        except Exception:
            logger.exception("Error while cancelling capture")
        try:
            self.service.cancel()
        except Exception:
            logger.exception("Error while cancelling translation")
        if self.server is not None:
            self.server.close()
        if self.tray is not None:
            self.tray.hide()
        logger.info("TransOverlay stopped")


# ------------------------------------------------------------------------- main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="transoverlay",
        description="TransOverlay — Windows 本地 AI 悬浮翻译",
    )
    parser.add_argument("--show", action="store_true", help="启动后立即显示翻译窗口")
    parser.add_argument("--text", metavar="TEXT", help="启动后立即翻译指定文本")
    parser.add_argument("--version", action="store_true", help="显示版本并退出")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.version:
        # A ``--windowed`` PyInstaller executable has no stdout unless launched
        # with a redirect; stay quiet instead of crashing in that case.
        if sys.stdout is not None:
            try:
                print(f"TransOverlay {__version__}")
            except OSError:
                pass
        return 0
    setup_logging()
    logger.info("TransOverlay %s starting", __version__)
    if os.name == "nt":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("thss192.TransOverlay")
        except (AttributeError, OSError):
            logger.debug("Could not set the Windows AppUserModelID", exc_info=True)

    app = QApplication([sys.argv[0]])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName("thss192")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    app.setWindowIcon(app_icon())

    name = instance_name()
    if notify_existing_instance(name, args.text):
        logger.info("Request forwarded to the running instance")
        return 0

    store = ConfigStore()
    first_run = not store.path.exists()
    config = store.load()
    provider = OllamaProvider(config.base_url, config.model)
    service = TranslationService(provider)
    overlay = TranslationOverlay(config, service)
    listener = HotkeyListener()
    capture = SelectionCapture()
    controller = ApplicationController(app, store, config, service, overlay, listener, capture)

    QLocalServer.removeServer(name)
    server = QLocalServer()
    if server.listen(name):
        controller.attach_server(server)
    else:
        logger.warning("Could not listen for a single-instance socket: %s", server.errorString())

    hotkey_error = ""
    try:
        listener.start(config.hotkey)
    except HotkeyError as exc:
        hotkey_error = str(exc)
        logger.warning("Hotkey unavailable: %s", exc)

    tray = controller.create_tray()

    if first_run:
        controller._save_config(show_error=False)
    if args.text:
        overlay.show_for_text(args.text)
    elif args.show or first_run or tray is None:
        overlay.show_manual()
    else:
        QTimer.singleShot(
            200,
            lambda: controller.show_tray_message(
                "TransOverlay 正在后台运行",
                f"选中文本后按 {config.hotkey}，即可悬浮翻译。",
            ),
        )

    if hotkey_error:
        def _warn_hotkey() -> None:
            QMessageBox.warning(
                None,
                "全局快捷键暂不可用",
                f"{hotkey_error}\n\n你仍可从系统托盘打开翻译窗口，或在「设置」中更换快捷键。",
            )

        QTimer.singleShot(250, _warn_hotkey)

    exit_code = app.exec()
    controller.shutdown()
    logger.info("TransOverlay exited with code %s", exit_code)
    return int(exit_code)
