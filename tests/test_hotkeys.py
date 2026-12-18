from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

import pytest
from PySide6.QtCore import QObject

from tests.helpers import wait_until
from transoverlay.system.hotkeys import (
    HOTKEY_ID,
    MOD_ALT,
    MOD_SHIFT,
    WM_HOTKEY,
    HotkeyError,
    HotkeyListener,
    parse_hotkey,
)


def test_parse_default_hotkey():
    hotkey = parse_hotkey("Alt+Shift+T")
    assert hotkey.modifiers == MOD_ALT | MOD_SHIFT
    assert hotkey.vk == ord("T")
    assert hotkey.text == "Alt+Shift+T"


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        ("ctrl+alt+k", "Ctrl+Alt+K"),
        ("Control+Shift+Q", "Ctrl+Shift+Q"),
        ("win+space", "Win+Space"),
        ("Meta+F12", "Win+F12"),
        ("ctrl+shift+win+F24", "Ctrl+Shift+Win+F24"),
        ("Alt+1", "Alt+1"),
        ("Shift+Ctrl+Alt+Del", "Ctrl+Alt+Shift+Delete"),
        ("Alt+PgDown", "Alt+PageDown"),
        ("Alt+Return", "Alt+Enter"),
        ("Ctrl+Control+A", "Ctrl+A"),
    ],
)
def test_parse_hotkey_aliases_and_canonical_order(spec, expected):
    assert parse_hotkey(spec).text == expected


@pytest.mark.parametrize(
    "spec",
    ["", "   ", "T", "Alt+Shift", "Alt+Shift+T+U", "Alt+Shift+NotAKey", "Alt++T", "Alt+Shift+Enter+Space"],
)
def test_parse_hotkey_rejects_invalid(spec):
    with pytest.raises(HotkeyError):
        parse_hotkey(spec)


@pytest.mark.skipif(os.name != "nt", reason="global hotkeys are Windows-only")
def test_listener_registers_stops_and_restarts(qapp):
    listener = HotkeyListener()
    try:
        try:
            hotkey = listener.start("Ctrl+Alt+Shift+F22")
        except HotkeyError as exc:
            pytest.skip(f"hotkey could not be registered in this session: {exc}")
        assert hotkey.text == "Ctrl+Alt+Shift+F22"
        listener.stop()
        assert listener.start("Ctrl+Alt+Shift+F22").text == "Ctrl+Alt+Shift+F22"
    finally:
        listener.stop()


@pytest.mark.skipif(os.name != "nt", reason="global hotkeys are Windows-only")
def test_listener_delivers_hotkey_message_as_qt_signal(qapp):
    """Post the same WM_HOTKEY the OS would deliver and check the queued signal."""

    class Receiver(QObject):
        def __init__(self):
            super().__init__()
            self.count = 0

        def bump(self):
            self.count += 1

    listener = HotkeyListener()
    receiver = Receiver()
    listener.hotkeyPressed.connect(receiver.bump)
    try:
        try:
            listener.start("Ctrl+Alt+Shift+F23")
        except HotkeyError as exc:
            pytest.skip(f"hotkey could not be registered in this session: {exc}")
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        assert user32.PostThreadMessageW(listener._thread_id, WM_HOTKEY, HOTKEY_ID, 0)
        assert wait_until(qapp, lambda: receiver.count >= 1, timeout=1.5)
        assert receiver.count == 1
    finally:
        listener.stop()
