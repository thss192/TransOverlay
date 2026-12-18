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
import threading

from PySide6.QtCore import QIODevice, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon

from . import APP_NAME, __version__, paths
from .config import AppConfig, ConfigStore
from .providers.factory import build_provider
from .providers.ollama import OllamaProvider
from .system.hotkeys import HotkeyError, HotkeyListener
from .system.secrets import SecretError, clear_api_key, load_api_key, save_api_key
from .ui.icons import app_icon
from .ui.model_setup import ModelSetupDialog
from .ui.overlay import TranslationOverlay
from .ui.settings import SettingsDialog
from .ui.text_translate import TextTranslateWindow
from .ui.theme import apply_theme
from .workers import TranslationService

logger = logging.getLogger(__name__)


class _ModelCheckBridge(QObject):
    finished = Signal(bool)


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


def notify_existing_instance(name: str) -> bool:
    socket = QLocalSocket()
    socket.connectToServer(name, QIODevice.OpenModeFlag.WriteOnly)
    if not socket.waitForConnected(350):
        return False
    payload = json.dumps({"action": "show"}, ensure_ascii=False).encode("utf-8") + b"\n"
    socket.write(payload)
    socket.flush()
    socket.waitForBytesWritten(700)
    socket.disconnectFromServer()
    return True


def probe_existing_instance(name: str, timeout_ms: int = 650) -> tuple[bool, str]:
    """Ask an existing instance for its version.

    Older builds do not understand the ``hello`` message and will not answer;
    the caller then knows an incompatible instance is still occupying the
    single-instance name and can tell the user instead of silently waking it.
    """
    socket = QLocalSocket()
    socket.connectToServer(name, QIODevice.OpenModeFlag.ReadWrite)
    if not socket.waitForConnected(350):
        return False, ""
    payload = json.dumps({"action": "hello", "version": __version__}).encode("utf-8") + b"\n"
    socket.write(payload)
    socket.flush()
    socket.waitForBytesWritten(400)
    version = ""
    if socket.waitForReadyRead(timeout_ms):
        raw = bytes(socket.readAll()).decode("utf-8", "replace").strip()
        try:
            reply = json.loads(raw.splitlines()[0]) if raw else {}
            if isinstance(reply, dict) and reply.get("action") == "hello":
                version = str(reply.get("version") or "")
        except (ValueError, UnicodeDecodeError):
            logger.debug("Existing instance answered with malformed hello payload")
    socket.disconnectFromServer()
    return True, version


class ApplicationController(QObject):
    """Wires the transparent overlay, show/hide hotkey, tray and settings."""

    def __init__(
        self,
        app: QApplication,
        store: ConfigStore,
        config: AppConfig,
        service: TranslationService,
        overlay: TranslationOverlay,
        listener: HotkeyListener,
    ) -> None:
        super().__init__()
        self.app = app
        self.store = store
        self.config = config
        self.service = service
        self.overlay = overlay
        self.listener = listener
        self.tray: QSystemTrayIcon | None = None
        self.tray_menu: QMenu | None = None
        self.server: QLocalServer | None = None
        self._shutdown_done = False
        self._tray_hint_shown = False
        self.text_dialog: TextTranslateWindow | None = None
        self._text_service: TranslationService | None = None
        self._overlay_target = config.target_language
        self._setup_dialog_open = False
        self._startup_check_done = False
        self._model_check_bridge = _ModelCheckBridge(self)
        self._model_check_bridge.finished.connect(self._on_model_check_finished)

        overlay.configChanged.connect(self._on_overlay_config_changed)
        overlay.settingsRequested.connect(self.open_settings)
        overlay.textModeRequested.connect(self.open_text_mode)
        overlay.quitRequested.connect(self.quit)
        overlay.dismissed.connect(self._on_overlay_dismissed)
        listener.hotkeyPressed.connect(self.on_hotkey)
        app.aboutToQuit.connect(self.shutdown)

    # ------------------------------------------------------------------- tray
    def create_tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.info("System tray is not available")
            return None
        tray = QSystemTrayIcon(app_icon(), self.app)
        menu = QMenu()
        toggle_action = menu.addAction("显示 / 隐藏翻译窗口")
        toggle_action.triggered.connect(self.toggle_window)
        text_action = menu.addAction("文本翻译…")
        text_action.triggered.connect(self.open_text_mode)
        menu.addSeparator()
        settings_action = menu.addAction("设置…")
        settings_action.triggered.connect(self.open_settings)
        setup_action = menu.addAction("模型设置向导…")
        setup_action.triggered.connect(self.open_model_setup)
        quit_action = menu.addAction("退出 TransOverlay")
        quit_action.triggered.connect(self.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        # Some Windows 11 configurations create the icon a moment after the
        # first show() call, and put new icons in the "^" overflow by default.
        # Show again once the event loop is running and record whether it is
        # actually visible for troubleshooting.
        QTimer.singleShot(400, self._confirm_tray_visible)
        self.tray = tray
        self.tray_menu = menu
        self._update_tray_tooltip()
        return tray

    def _confirm_tray_visible(self) -> None:
        if self.tray is None:
            return
        if not self.tray.isVisible():
            self.tray.show()
        logger.info("System tray icon visible=%s", self.tray.isVisible())

    def _update_tray_tooltip(self) -> None:
        if self.tray is not None:
            self.tray.setToolTip(
                f"TransOverlay {__version__} · 透明屏幕翻译\n{self.config.hotkey} · 显示/隐藏悬浮窗"
            )

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_screen_mode()

    def show_tray_message(self, title: str, message: str, msecs: int = 4500) -> None:
        if self.tray is not None:
            self.tray.showMessage(title, message, app_icon(), msecs)

    # ------------------------------------------------------------- user actions
    def on_hotkey(self) -> None:
        self.toggle_window()

    def toggle_window(self) -> None:
        if self.text_dialog is not None and self.text_dialog.isVisible():
            self.open_screen_mode()
            return
        self.overlay.toggle_window()

    # --------------------------------------------------------------- text mode
    def open_text_mode(self) -> None:
        """Switch from the screen overlay to the traditional text window."""
        if self.text_dialog is None:
            self._text_service = TranslationService(self.service.provider)
            self.text_dialog = TextTranslateWindow(
                self._text_service, self.config.target_language
            )
            self.text_dialog.screenModeRequested.connect(self.open_screen_mode)
        self.overlay.flush_geometry()
        self.overlay.suspend_for_text_mode()
        self.text_dialog.show()
        self.text_dialog.raise_()
        self.text_dialog.activateWindow()
        self.text_dialog.source_edit.setFocus()

    def open_screen_mode(self) -> None:
        """Switch from the text window back to the screen overlay."""
        if self.text_dialog is not None:
            self.text_dialog.hide()
        self.overlay.show_window()

    # ---------------------------------------------------------------- settings
    def open_settings(self) -> None:
        self.overlay.flush_geometry()
        dialog = SettingsDialog(self.config)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        wants_setup = dialog.wants_model_setup()
        new_config = dialog.result_config()
        dialog.deleteLater()
        if wants_setup:
            self.open_model_setup()
            return
        if accepted and new_config is not None:
            self._apply_settings(new_config)

    def _apply_settings(self, new_config: AppConfig, *, force_translation_refresh: bool = False) -> None:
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
            force_translation_refresh
            or new_config.target_language != old.target_language
            or new_config.backend != old.backend
            or new_config.base_url != old.base_url
            or new_config.model != old.model
            or new_config.remote_base_url != old.remote_base_url
            or new_config.remote_model != old.remote_model
        )
        if translation_changed:
            provider = build_provider(new_config)
            self.service.set_provider(provider)
            if self._text_service is not None:
                self._text_service.set_provider(provider)
        self.config = new_config
        self.overlay.apply_config(new_config)
        if self.text_dialog is not None and new_config.target_language != old.target_language:
            self.text_dialog.set_target_code(new_config.target_language)
        self._overlay_target = new_config.target_language
        self._save_config(show_error=True)
        self._update_tray_tooltip()
        if translation_changed:
            self.overlay.reset_for_settings()

    # ---------------------------------------------------------- model setup
    def start_startup_model_check(self) -> None:
        """Open the setup guide lazily when the configured backend is not ready."""
        if self._startup_check_done:
            return
        self._startup_check_done = True
        if self.config.backend == "openai":
            if not load_api_key():
                QTimer.singleShot(0, self.open_model_setup)
            return
        provider = self.service.provider
        if not isinstance(provider, OllamaProvider):
            return
        required = self.config.model.strip()

        def work() -> None:
            ok = False
            try:
                models = provider.list_models()
                names = [model.name for model in models]
                if required:
                    ok = any(
                        name == required
                        or name == required + ":latest"
                        or name.split(":", 1)[0] == required
                        for name in names
                    )
                else:
                    ok = bool(models)
            except Exception:
                logger.info("Model preflight failed; a setup guide will be offered", exc_info=True)
                ok = False
            try:
                self._model_check_bridge.finished.emit(ok)
            except RuntimeError:
                pass

        threading.Thread(target=work, name="TransOverlayModelPreflight", daemon=True).start()

    def _on_model_check_finished(self, ok: bool) -> None:
        if not ok and not self._setup_dialog_open:
            self.open_model_setup()

    def open_model_setup(self) -> None:
        if self._setup_dialog_open:
            return
        self._setup_dialog_open = True
        try:
            dialog = ModelSetupDialog(self.config, load_api_key())
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            new_config = dialog.result_config()
            api_key = dialog.result_api_key()
            dialog.deleteLater()
        finally:
            self._setup_dialog_open = False
        if not accepted or new_config is None:
            return
        if new_config.backend == "openai":
            try:
                save_api_key(api_key)
            except (SecretError, OSError) as exc:
                QMessageBox.warning(
                    None,
                    "无法保存 API 密钥",
                    f"没有切换到远程 API，因为密钥无法安全保存：\n{exc}",
                )
                return
        elif self.config.backend == "openai":
            # Switching back to local Ollama removes the stored remote secret.
            clear_api_key()
        self._apply_settings(new_config, force_translation_refresh=True)

    def _on_overlay_config_changed(self) -> None:
        self._save_config(show_error=False)
        if self.text_dialog is not None and self.config.target_language != self._overlay_target:
            self._overlay_target = self.config.target_language
            self.text_dialog.set_target_code(self.config.target_language)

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
                        payload = json.loads(raw.splitlines()[0])
                        if isinstance(payload, dict):
                            action = payload.get("action")
                            if action == "hello":
                                reply = (
                                    json.dumps({"action": "hello", "version": __version__})
                                    + "\n"
                                ).encode("utf-8")
                                socket.write(reply)
                                socket.flush()
                                socket.waitForBytesWritten(300)
                            elif action == "show":
                                self.open_screen_mode()
            except Exception:
                logger.warning("Ignoring malformed instance message", exc_info=True)
            finally:
                socket.disconnectFromServer()
                socket.deleteLater()

    # -------------------------------------------------------------------- exit
    def _on_overlay_dismissed(self) -> None:
        if self.tray is None:
            self.quit()
            return
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.show_tray_message(
                "TransOverlay 仍在运行",
                f"悬浮窗已隐藏。若任务栏上没看到 TransOverlay 图标，请点击右下角 ^ 展开隐藏图标并把它拖到任务栏；也可按 {self.config.hotkey} 重新显示。",
                7000,
            )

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
            self.overlay.shutdown()
        except Exception:
            logger.exception("Error while shutting down overlay")
        try:
            self.service.cancel()
        except Exception:
            logger.exception("Error while cancelling translation")
        if self.text_dialog is not None:
            try:
                self.text_dialog.shutdown()
            except Exception:
                logger.exception("Error while shutting down the text translator")
        if self.server is not None:
            self.server.close()
        if self.tray is not None:
            self.tray.hide()
        logger.info("TransOverlay stopped")


# ------------------------------------------------------------------------- main
def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="transoverlay",
        description="TransOverlay — Windows 透明悬浮窗屏幕翻译",
    )
    parser.add_argument("--show", action="store_true", help="显示翻译窗口（默认即显示）")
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
    connected, existing_version = probe_existing_instance(name)
    if connected:
        if existing_version == __version__:
            notify_existing_instance(name)
            logger.info("Request forwarded to the running instance")
            return 0
        if existing_version:
            detail = (
                f"检测到 TransOverlay {existing_version} 正在运行，而本次启动的是 {__version__}。\n\n"
                "请先从系统托盘（Windows 11 可能位于右下角 ^ 隐藏图标区）或任务管理器退出旧实例，"
                "再启动新版本。"
            )
        else:
            detail = (
                "检测到已有旧版 TransOverlay 正在运行，但旧版不支持版本握手。\n\n"
                f"为了使用 {__version__}，请先在任务管理器结束旧的 TransOverlay.exe，"
                "从托盘退出也可以，然后再启动本版本。"
            )
        QMessageBox.information(None, f"TransOverlay {__version__}", detail)
        return 0

    store = ConfigStore()
    logger.info("Config file: %s", store.path)
    first_run = not store.path.exists()
    config = store.load()
    provider = build_provider(config)
    service = TranslationService(provider)
    overlay = TranslationOverlay(config, service)
    listener = HotkeyListener()
    controller = ApplicationController(app, store, config, service, overlay, listener)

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

    controller.create_tray()

    if first_run:
        controller._save_config(show_error=False)
    overlay.show_window()
    QTimer.singleShot(700, controller.start_startup_model_check)

    if hotkey_error:
        def _warn_hotkey() -> None:
            QMessageBox.warning(
                None,
                "全局快捷键暂不可用",
                f"{hotkey_error}\n\n你仍可从系统托盘显示/隐藏悬浮窗，或在「设置」中更换快捷键。",
            )

        QTimer.singleShot(250, _warn_hotkey)

    exit_code = app.exec()
    controller.shutdown()
    logger.info("TransOverlay exited with code %s", exit_code)
    return int(exit_code)
