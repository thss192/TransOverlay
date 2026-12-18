"""Capture the selected text of another application.

Windows has no universal "get selection" API.  The reliable cross-application
route is to synthesise Ctrl+C in the foreground application, watch the
clipboard sequence number, read the new text and then restore what was on the
clipboard before.  This module hides those timing details behind a few Qt
signals.
"""

from __future__ import annotations

import ctypes
import logging
import os
import time
from ctypes import wintypes

from PySide6.QtCore import QMimeData, QObject, QTimer, Signal
from PySide6.QtGui import QClipboard, QGuiApplication

from ..textproc import clean_captured_text

logger = logging.getLogger(__name__)

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LWIN = 0x5B
VK_RWIN = 0x5C
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

_MODIFIER_KEYS = (
    VK_SHIFT,
    VK_CONTROL,
    VK_MENU,
    VK_LWIN,
    VK_RWIN,
    0xA0,
    0xA1,
    0xA2,
    0xA3,
    0xA4,
    0xA5,
)

if os.name == "nt":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.GetClipboardSequenceNumber.argtypes = []
    _user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT

    _ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", _ULONG_PTR),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]
else:  # pragma: no cover
    _user32 = None
    _INPUT = None


def modifiers_pressed() -> bool:
    if _user32 is None:
        return False
    return any(bool(_user32.GetAsyncKeyState(vk) & 0x8000) for vk in _MODIFIER_KEYS)


def clipboard_sequence_number() -> int:
    if _user32 is None:
        return 0
    return int(_user32.GetClipboardSequenceNumber())


def send_ctrl_c() -> None:
    """Synthesise a Ctrl+C key press to the current foreground window."""
    if os.name != "nt" or _user32 is None or _INPUT is None:
        raise OSError("剪贴板捕获仅支持 Windows")
    events = (
        (VK_CONTROL, False),
        (ord("C"), False),
        (ord("C"), True),
        (VK_CONTROL, True),
    )
    inputs = (_INPUT * len(events))()
    for index, (vk, is_up) in enumerate(events):
        inputs[index].type = INPUT_KEYBOARD
        inputs[index].ki.wVk = vk
        inputs[index].ki.wScan = 0
        inputs[index].ki.dwFlags = KEYEVENTF_KEYUP if is_up else 0
        inputs[index].ki.time = 0
        inputs[index].ki.dwExtraInfo = 0
    sent = _user32.SendInput(len(events), ctypes.byref(inputs), ctypes.sizeof(_INPUT))
    if sent != len(events):
        raise OSError(f"SendInput 只发送了 {sent}/{len(events)} 个键盘事件")


def snapshot_clipboard(clipboard: QClipboard) -> tuple[QMimeData | None, bool]:
    """Deep-copy the clipboard as QMimeData.

    Returns ``(backup, had_content)``.  ``backup`` is ``None`` when there was
    nothing or nothing could be copied.  Restoring complex native formats is
    best effort; plain text, HTML, URLs and images round-trip well.
    """
    try:
        source = clipboard.mimeData(QClipboard.Mode.Clipboard)
    except Exception:  # pragma: no cover - defensive
        logger.exception("Could not access clipboard")
        return None, False
    if source is None:
        return None, False
    try:
        formats = list(source.formats())
    except Exception:  # pragma: no cover - Qt wrapper can raise several types
        logger.debug("Could not list clipboard formats", exc_info=True)
        formats = []
    if not formats:
        return None, False

    copy = QMimeData()
    copied = False
    for fmt in formats:
        try:
            data = source.data(fmt)
            if data is not None and not data.isEmpty():
                copy.setData(fmt, bytes(data))
                copied = True
        except Exception:
            logger.debug("Skipping clipboard format %s", fmt, exc_info=True)
    try:
        if source.hasImage():
            image = source.imageData()
            if image is not None and not image.isNull():
                copy.setImageData(image)
                copied = True
        if source.hasUrls():
            urls = source.urls()
            if urls:
                copy.setUrls(urls)
                copied = True
        if source.hasHtml():
            html = source.html()
            if html:
                copy.setHtml(html)
                copied = True
    except Exception:
        logger.debug("Could not copy rich clipboard data", exc_info=True)
    return (copy if copied else None), True


class SelectionCapture(QObject):
    """On ``start``: Ctrl+C the selected text, emit ``captured`` or ``failed``."""

    captured = Signal(str)
    failed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._tick)
        self._active = False
        self._phase = "idle"
        self._deadline = 0.0
        self._settle_until = 0.0
        self._sequence = 0
        self._snapshot: QMimeData | None = None
        self._had_content = False
        self._backup_pending = False
        self._restore_backup = True

    @property
    def active(self) -> bool:
        return self._active

    def start(self, restore_clipboard: bool = True) -> None:
        if self._active:
            self.cancel()
        self._restore_backup = bool(restore_clipboard)
        self._snapshot = None
        self._had_content = False
        self._backup_pending = False
        self._active = True
        self._phase = "release"
        self._deadline = time.monotonic() + 1.2
        self._timer.start()
        self._tick()

    def cancel(self) -> None:
        if not self._active:
            return
        self._timer.stop()
        self._active = False
        self._phase = "idle"
        self._restore_previous()

    def _tick(self) -> None:
        if not self._active:
            return
        now = time.monotonic()
        if self._phase == "release":
            if modifiers_pressed():
                if now >= self._deadline:
                    self._fail()
                return
            self._begin_copy()
            return

        if self._phase not in ("waiting", "settling"):
            return

        seq = clipboard_sequence_number()
        if seq != self._sequence:
            self._sequence = seq
            if self._phase == "waiting":
                self._phase = "settling"
                self._settle_until = now + 0.045
            else:
                self._settle_until = now + 0.03

        if self._phase == "settling" and now >= self._settle_until:
            self._complete()
        elif now >= self._deadline:
            if self._phase == "settling":
                self._complete()
            else:
                self._fail()

    def _begin_copy(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            self._fail()
            return
        clipboard = app.clipboard()
        self._sequence = clipboard_sequence_number()
        self._snapshot, self._had_content = snapshot_clipboard(clipboard)
        self._backup_pending = True
        self._phase = "waiting"
        self._deadline = time.monotonic() + 0.9
        try:
            send_ctrl_c()
        except OSError:
            logger.warning("Could not synthesise Ctrl+C", exc_info=True)
            self._fail()

    def _complete(self) -> None:
        self._timer.stop()
        app = QGuiApplication.instance()
        text = ""
        if app is not None:
            try:
                text = app.clipboard().text(QClipboard.Mode.Clipboard) or ""
            except Exception:
                logger.exception("Could not read captured clipboard text")
        cleaned = clean_captured_text(text)
        self._restore_previous()
        self._active = False
        self._phase = "idle"
        if cleaned:
            self.captured.emit(cleaned)
        else:
            self.failed.emit()

    def _fail(self) -> None:
        self._timer.stop()
        self._active = False
        self._phase = "idle"
        self._restore_previous()
        self.failed.emit()

    def _restore_previous(self) -> None:
        if not self._backup_pending:
            return
        self._backup_pending = False
        snapshot = self._snapshot
        had_content = self._had_content
        self._snapshot = None
        if not self._restore_backup:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        clipboard = app.clipboard()
        try:
            if snapshot is not None:
                clipboard.setMimeData(snapshot, QClipboard.Mode.Clipboard)
            elif not had_content:
                clipboard.clear(QClipboard.Mode.Clipboard)
            # If there was content but it could not be backed up, leave the
            # copied text in place rather than destroying the only copy.
        except Exception:
            logger.exception("Could not restore the previous clipboard")
