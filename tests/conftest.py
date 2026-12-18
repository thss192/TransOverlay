from __future__ import annotations

import os
import tempfile

# Must be set before any test imports PySide6.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("TRANSOVERLAY_CONFIG_DIR", tempfile.mkdtemp(prefix="transoverlay-test-cfg-"))
os.environ.setdefault("TRANSOVERLAY_LOG_DIR", tempfile.mkdtemp(prefix="transoverlay-test-log-"))

import pytest
from PySide6.QtWidgets import QApplication

from transoverlay.ui.theme import apply_theme


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    app.setQuitOnLastWindowClosed(False)
    yield app
    app.processEvents()
