"""Parse hotkey strings and listen for a Windows global hotkey.

The listener lives on its own thread with a classic Win32 message loop.  That
keeps the Qt GUI thread free and avoids depending on private Qt native-event
APIs that differ between PySide6 releases.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0x5456  # "TV" — only used inside our own listener thread.

_MODIFIER_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "option": "Alt",
    "shift": "Shift",
    "win": "Win",
    "windows": "Win",
    "meta": "Win",
    "super": "Win",
    "cmd": "Win",
    "command": "Win",
}
_MODIFIER_BITS = {"Ctrl": MOD_CONTROL, "Alt": MOD_ALT, "Shift": MOD_SHIFT, "Win": MOD_WIN}
_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")

_NAMED_KEYS: dict[str, tuple[str, int]] = {
    "space": ("Space", 0x20),
    "tab": ("Tab", 0x09),
    "enter": ("Enter", 0x0D),
    "return": ("Enter", 0x0D),
    "escape": ("Esc", 0x1B),
    "esc": ("Esc", 0x1B),
    "backspace": ("Backspace", 0x08),
    "insert": ("Insert", 0x2D),
    "ins": ("Insert", 0x2D),
    "delete": ("Delete", 0x2E),
    "del": ("Delete", 0x2E),
    "home": ("Home", 0x24),
    "end": ("End", 0x23),
    "pageup": ("PageUp", 0x21),
    "pgup": ("PageUp", 0x21),
    "pagedown": ("PageDown", 0x22),
    "pgdown": ("PageDown", 0x22),
    "up": ("Up", 0x26),
    "down": ("Down", 0x28),
    "left": ("Left", 0x25),
    "right": ("Right", 0x27),
    "printscreen": ("PrintScreen", 0x2C),
    "prtsc": ("PrintScreen", 0x2C),
    "pause": ("Pause", 0x13),
    "capslock": ("CapsLock", 0x14),
    "numlock": ("NumLock", 0x90),
    "scrolllock": ("ScrollLock", 0x91),
}
for _i in range(1, 25):
    _NAMED_KEYS[f"f{_i}"] = (f"F{_i}", 0x70 + _i - 1)


class HotkeyError(ValueError):
    """Invalid hotkey syntax or a hotkey Windows refused to register."""


@dataclass(frozen=True)
class Hotkey:
    modifiers: int
    vk: int
    modifier_names: tuple[str, ...]
    key_name: str

    @property
    def text(self) -> str:
        return "+".join((*self.modifier_names, self.key_name))


def _parse_key(raw: str) -> tuple[str, int]:
    token = raw.strip()
    low = token.lower()
    if low in _NAMED_KEYS:
        return _NAMED_KEYS[low]
    if len(token) == 1:
        ch = token.upper()
        if ("A" <= ch <= "Z") or ("0" <= ch <= "9"):
            return ch, ord(ch)
    raise HotkeyError(f"不支持的按键：{raw}")


def parse_hotkey(spec: str) -> Hotkey:
    """Parse e.g. ``Alt+Shift+T`` into modifier flags and a virtual-key code."""
    if not isinstance(spec, str) or not spec.strip():
        raise HotkeyError("快捷键不能为空")
    tokens = [part.strip() for part in spec.replace("＋", "+").split("+")]
    if any(not token for token in tokens):
        raise HotkeyError("快捷键格式不正确，例如：Alt+Shift+T")

    modifiers: set[str] = set()
    key_token: str | None = None
    for token in tokens:
        canonical = _MODIFIER_ALIASES.get(token.lower())
        if canonical is not None:
            modifiers.add(canonical)
            continue
        if key_token is not None:
            raise HotkeyError("快捷键只能包含一个主按键")
        key_token = token

    if key_token is None:
        raise HotkeyError("快捷键缺少主按键，例如：Alt+Shift+T")
    if not modifiers:
        raise HotkeyError("快捷键至少需要 Ctrl、Alt、Shift 或 Win 中的一个修饰键")

    key_name, vk = _parse_key(key_token)
    ordered = tuple(name for name in _MODIFIER_ORDER if name in modifiers)
    flags = 0
    for name in ordered:
        flags |= _MODIFIER_BITS[name]
    return Hotkey(modifiers=flags, vk=vk, modifier_names=ordered, key_name=key_name)


if os.name == "nt":
    from ctypes import wintypes

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    _user32.RegisterHotKey.restype = wintypes.BOOL
    _user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.UnregisterHotKey.restype = wintypes.BOOL
    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostThreadMessageW.restype = wintypes.BOOL
    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
else:  # pragma: no cover - the app is Windows-only, kept importable for tests elsewhere.
    _user32 = None
    _kernel32 = None


class HotkeyListener(QObject):
    """Emits ``hotkeyPressed`` (from the listener thread) when the hotkey fires."""

    hotkeyPressed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._registered = False
        self._ready = threading.Event()
        self._startup_error: str | None = None

    def start(self, spec: str) -> Hotkey:
        """Register ``spec``, replacing any previous registration."""
        if os.name != "nt" or _user32 is None or _kernel32 is None:
            raise HotkeyError("全局快捷键仅支持 Windows")
        hotkey = parse_hotkey(spec)
        self.stop()
        self._ready.clear()
        self._startup_error = None
        self._thread = threading.Thread(
            target=self._loop,
            args=(hotkey,),
            name="TransOverlayHotkey",
            daemon=True,
        )
        self._thread.start()
        if not self._ready.wait(2.0):
            raise HotkeyError("启动全局快捷键监听超时，请重试。")
        if self._startup_error:
            self._thread = None
            raise HotkeyError(self._startup_error)
        return hotkey

    def _loop(self, hotkey: Hotkey) -> None:
        assert _user32 is not None and _kernel32 is not None
        self._thread_id = int(_kernel32.GetCurrentThreadId())
        ok = _user32.RegisterHotKey(
            None,
            HOTKEY_ID,
            hotkey.modifiers | MOD_NOREPEAT,
            hotkey.vk,
        )
        if not ok:
            error = ctypes.get_last_error()
            if error == 1409:
                self._startup_error = "这个快捷键已被其他程序占用，请换一组组合键。"
            else:
                self._startup_error = f"注册全局快捷键失败（Windows 错误 {error}）。"
            self._thread_id = None
            self._ready.set()
            return

        self._registered = True
        self._ready.set()
        msg = wintypes.MSG()
        try:
            while True:
                result = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                if msg.message == WM_HOTKEY and int(msg.wParam) == HOTKEY_ID:
                    self.hotkeyPressed.emit()
        finally:
            if self._registered:
                _user32.UnregisterHotKey(None, HOTKEY_ID)
                self._registered = False
            self._thread_id = None

    def stop(self) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread_id = self._thread_id
            if thread_id:
                _user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)
            thread.join(timeout=1.0)
        self._thread = None
        self._thread_id = None
        self._registered = False
