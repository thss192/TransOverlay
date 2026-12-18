from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QClipboard, QGuiApplication

from tests.helpers import settle
from transoverlay.system.capture import (
    clipboard_sequence_number,
    snapshot_clipboard,
)


def _fake_clipboard(mime: QMimeData):
    return SimpleNamespace(mimeData=lambda mode=None: mime)


def test_snapshot_clipboard_deep_copies_text_and_html():
    source = QMimeData()
    source.setText("old text")
    source.setHtml("<b>old text</b>")
    backup, had_content = snapshot_clipboard(_fake_clipboard(source))
    assert had_content is True
    assert backup is not None
    source.setText("changed")
    source.setHtml("<i>changed</i>")
    assert backup.text() == "old text"
    assert backup.html() == "<b>old text</b>"


def test_snapshot_clipboard_handles_empty():
    backup, had_content = snapshot_clipboard(_fake_clipboard(QMimeData()))
    assert backup is None
    assert had_content is False


def test_snapshot_clipboard_handles_none():
    backup, had_content = snapshot_clipboard(SimpleNamespace(mimeData=lambda mode=None: None))
    assert backup is None
    assert had_content is False


def test_snapshot_clipboard_preserves_urls():
    source = QMimeData()
    source.setUrls([__import__("PySide6.QtCore", fromlist=["QUrl"]).QUrl("https://example.com/a")])
    backup, had_content = snapshot_clipboard(_fake_clipboard(source))
    assert had_content is True
    assert backup is not None
    assert [url.toString() for url in backup.urls()] == ["https://example.com/a"]


def test_clipboard_roundtrip_with_offscreen_clipboard(qapp):
    clipboard = QGuiApplication.clipboard()
    original = QMimeData()
    original.setText("keep me")
    original.setHtml("<p>keep me</p>")
    clipboard.setMimeData(original)
    backup, had_content = snapshot_clipboard(clipboard)
    assert had_content is True
    assert backup is not None

    clipboard.setText("copied selection")
    assert clipboard.text() == "copied selection"
    clipboard.setMimeData(backup, QClipboard.Mode.Clipboard)
    assert clipboard.text() == "keep me"
    assert "keep me" in clipboard.mimeData().html()
    clipboard.clear()
    settle(qapp, 0.02)
    clipboard.clear()


def test_clipboard_sequence_number_is_an_integer():
    # On non-Windows this returns 0; on Windows it returns a live counter.
    assert isinstance(clipboard_sequence_number(), int)
