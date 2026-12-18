"""Render README screenshots from the real widgets, on a soft abstract backdrop.

This is a documentation helper, not part of the running application.  Run on
Windows with the project's virtual environment (real system fonts required):

    .venv\\Scripts\\python.exe scripts\\make_docs_screenshots.py

The translation shown in the overlay screenshot is the real output of the
local qwen2.5:0.5b model for that English sentence.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from transoverlay.config import AppConfig
from transoverlay.providers.base import (
    ModelInfo,
    TranslationCancelled,
    TranslationProvider,
)
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.ui.settings import SettingsDialog
from transoverlay.ui.theme import apply_theme
from transoverlay.workers import TranslationService

DOCS = ROOT / "docs"

SOURCE = "Small steps every day add up to big changes."
REAL_OUTPUT_PIECES = ["每天的小步", "积累成", "大的变化。"]
DEMO_MODEL = "qwen2.5:0.5b"

DEMO_MODELS = [
    ModelInfo("qwen2.5:0.5b", 397_807_936, "0.5B", "Q4_K_M"),
    ModelInfo("llama3.2:latest", 2_019_377_376, "3.2B", "Q4_K_M"),
    ModelInfo("llama3.2:1b", 1_321_082_688, "1.2B", "Q4_K_M"),
    ModelInfo("deepseek-r1:latest", 4_683_073_184, "7.6B", "Q4_K_M"),
    ModelInfo("deepseek-r1:8b", 4_920_736_320, "8.0B", "Q4_K_M"),
    ModelInfo("deepseek-r1:7b", 4_683_073_184, "7.6B", "Q4_K_M"),
]


class _DemoProvider(TranslationProvider):
    def __init__(self) -> None:
        self.calls = []

    def list_models(self) -> list[ModelInfo]:
        return list(DEMO_MODELS)

    def resolve_model(self) -> str:
        return DEMO_MODEL

    def chat_stream(self, model, messages, cancel):
        self.calls.append(messages)
        for piece in REAL_OUTPUT_PIECES:
            if cancel.is_set():
                raise TranslationCancelled()
            time.sleep(0.015)
            yield piece


def backdrop(width: int, height: int) -> Image.Image:
    top = (236, 243, 255)
    bottom = (248, 241, 255)
    base = Image.new("RGB", (width, height))
    pixels = base.load()
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        for x in range(width):
            pixels[x, y] = color
    base = base.convert("RGBA")

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse(
        (-width * 0.12, -height * 0.26, width * 0.46, height * 0.72),
        fill=(96, 139, 255, 118),
    )
    draw.ellipse(
        (width * 0.62, height * 0.44, width * 1.18, height * 1.14),
        fill=(172, 121, 255, 116),
    )
    draw.ellipse(
        (width * 0.72, -height * 0.24, width * 1.03, height * 0.26),
        fill=(86, 222, 205, 98),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(40, width // 18)))
    return Image.alpha_composite(base, glow)


def paint_onto_backdrop(raw_path: Path, out_path: Path, canvas: tuple[int, int]) -> None:
    widget = Image.open(raw_path).convert("RGBA")
    bg = backdrop(*canvas)
    x = (canvas[0] - widget.width) // 2
    y = (canvas[1] - widget.height) // 2
    bg.alpha_composite(widget, (x, y))
    bg.convert("RGB").save(out_path, format="PNG", optimize=True)


def pump(app: QApplication, predicate, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()


def main() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)
    with tempfile.TemporaryDirectory(prefix="transoverlay-docs-") as tmp:
        tmp_path = Path(tmp)

        # ---- Overlay with a finished, real translation ----------------------
        provider = _DemoProvider()
        service = TranslationService(provider)
        overlay = TranslationOverlay(AppConfig(model=DEMO_MODEL), service)
        overlay.show_for_text(SOURCE)
        pump(app, lambda: overlay.state == "done", 8.0)
        for _ in range(12):
            app.processEvents()
            time.sleep(0.02)
        raw_overlay = tmp_path / "overlay.png"
        overlay.grab().save(str(raw_overlay), "PNG")
        print("overlay state:", overlay.state, "| result:", overlay.result_edit.toPlainText())
        print("overlay raw pixels:", Image.open(raw_overlay).size)
        paint_onto_backdrop(raw_overlay, DOCS / "screenshot.png", (1500, 940))
        overlay.dismiss()
        overlay.deleteLater()
        app.processEvents()

        # ---- Settings dialog with a populated model picker ------------------
        dialog = SettingsDialog(AppConfig(model=""))
        dialog._probe_started = True  # use deterministic demo models, no live probe
        dialog.show()
        pump(app, lambda: False, 0.08)
        dialog._on_probe_finished(dialog._probe_id, DEMO_MODELS, "")
        pump(app, lambda: False, 0.08)
        raw_settings = tmp_path / "settings.png"
        dialog.grab().save(str(raw_settings), "PNG")
        print("settings raw pixels:", Image.open(raw_settings).size)
        paint_onto_backdrop(raw_settings, DOCS / "settings.png", (1120, 1260))
        dialog.close()
        dialog.deleteLater()
        app.processEvents()
    print("Wrote", DOCS / "screenshot.png", "and", DOCS / "settings.png")


if __name__ == "__main__":
    main()
