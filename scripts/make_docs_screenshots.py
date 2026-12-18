"""Render the README screenshots from the real widgets on a mock desktop page.

Run on Windows with the project's virtual environment (real system fonts):
    .venv\\Scripts\\python.exe scripts\\make_docs_screenshots.py

The screen-OCR step is scripted with the geometry of the rendered English
sentence so the docs are reproducible without a live screen capture.  The
translations shown are the actual outputs of the local qwen2.5:0.5b model for
those sentences.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "windows")

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from transoverlay.config import AppConfig
from transoverlay.ocr import OcrLine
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
MODEL = "qwen2.5:0.5b"
SCALE = 1.5

# Logical layout of the hero screenshot, multiplied by SCALE for pixels.
IMAGE_LOGICAL = (1120, 680)
OVERLAY_LOGICAL = (240, 150, 860, 420)  # x, y, width, height
TOOLBAR_LOGICAL = 36

SOURCE_LINES = [
    "The quick brown fox jumps over the lazy dog.",
    "Small steps every day add up to big changes.",
    "Open source tools make everyday work easier.",
]
OUTPUT_PIECES = {
    SOURCE_LINES[0]: ["敏捷的棕色狐狸", "跳过了懒狗。"],
    SOURCE_LINES[1]: ["每天的小步积累成大的改变。"],
    SOURCE_LINES[2]: ["开源工具让日常工作更容易。"],
}

DEMO_MODELS = [
    ModelInfo("qwen2.5:0.5b", 397_807_936, "0.5B", "Q4_K_M"),
    ModelInfo("llama3.2:latest", 2_019_377_376, "3.2B", "Q4_K_M"),
    ModelInfo("llama3.2:1b", 1_321_082_688, "1.2B", "Q4_K_M"),
    ModelInfo("deepseek-r1:latest", 4_683_073_184, "7.6B", "Q4_K_M"),
    ModelInfo("deepseek-r1:8b", 4_920_736_320, "8.0B", "Q4_K_M"),
    ModelInfo("deepseek-r1:7b", 4_683_073_184, "7.6B", "Q4_K_M"),
]


class _DemoOcr:
    def __init__(self, lines: list[OcrLine]) -> None:
        self._lines = lines

    def recognize(self, image):
        return list(self._lines)


class _DemoProvider(TranslationProvider):
    def list_models(self):
        return list(DEMO_MODELS)

    def resolve_model(self):
        return MODEL

    def chat_stream(self, model, messages, cancel):
        source = messages[1]["content"]
        pieces = OUTPUT_PIECES.get(source, [source])
        for piece in pieces:
            if cancel.is_set():
                raise TranslationCancelled()
            time.sleep(0.025)
            yield piece


def _font(path_names: tuple[str, ...], size: int):
    for name in path_names:
        path = Path(r"C:\Windows\Fonts") / name
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _gradient(size: tuple[int, int], top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    width, height = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(round(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    return image.convert("RGBA")


def _glow_backdrop(size: tuple[int, int]) -> Image.Image:
    width, height = size
    base = _gradient(size, (236, 243, 255), (248, 241, 255))
    glow = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse((-width * 0.12, -height * 0.26, width * 0.46, height * 0.72), fill=(96, 139, 255, 118))
    draw.ellipse((width * 0.62, height * 0.44, width * 1.18, height * 1.14), fill=(172, 121, 255, 116))
    draw.ellipse((width * 0.72, -height * 0.24, width * 1.03, height * 0.26), fill=(86, 222, 205, 98))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(40, width // 18)))
    return Image.alpha_composite(base, glow)


def _pump(app: QApplication, predicate, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app.processEvents()


def build_article_and_ocr_lines() -> tuple[Image.Image, list[OcrLine]]:
    """Paint a mock desktop article and return its English lines for OCR."""
    width, height = (round(v * SCALE) for v in IMAGE_LOGICAL)
    image = _glow_backdrop((width, height))
    ox, oy, ow, oh = (round(v * SCALE) for v in OVERLAY_LOGICAL)
    toolbar_px = round(TOOLBAR_LOGICAL * SCALE)
    canvas_x, canvas_y = ox, oy + toolbar_px
    canvas_w, canvas_h = ow, oh - toolbar_px

    # Page shadow + rounded page.
    page = (round(170 * SCALE), round(90 * SCALE), round(1170 * SCALE), round(670 * SCALE))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (page[0], page[1] + 18, page[2], page[3] + 18), radius=34, fill=(37, 53, 96, 80)
    )
    shadow = shadow.filter(ImageFilter.GaussianBlur(34))
    image = Image.alpha_composite(image, shadow)
    page_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(page_layer).rounded_rectangle(page, radius=30, fill=(252, 253, 255, 252))
    image = Image.alpha_composite(image, page_layer)
    draw = ImageDraw.Draw(image)

    text_x = round(210 * SCALE)
    eyebrow_font = _font(("segoeuib.ttf", "segoeui.ttf"), round(13 * SCALE))
    title_font = _font(("segoeuib.ttf", "segoeui.ttf"), round(36 * SCALE))
    draw.text(
        (text_x, round(92 * SCALE)),
        "DAILY NOTES   ·   DESKTOP READING",
        font=eyebrow_font,
        fill="#7387AE",
        anchor="ls",
    )
    draw.text(
        (text_x, round(137 * SCALE)),
        "A little progress, every day.",
        font=title_font,
        fill="#14223B",
        anchor="ls",
    )

    # Draw the English source lines at positions that the scripted OCR
    # geometry below points at.  The opaque translated blocks will cover them.
    line_x = canvas_x + round(46 * SCALE)
    baselines = [round(84 * SCALE), round(176 * SCALE), round(268 * SCALE)]
    for size in range(round(29 * SCALE), 20, -1):
        body_font = _font(("segoeui.ttf",), size)
        boxes = [draw.textbbox((line_x, canvas_y + baseline), text, font=body_font, anchor="ls") for text, baseline in zip(SOURCE_LINES, baselines)]
        if max(box[2] for box in boxes) <= canvas_x + canvas_w - round(28 * SCALE):
            break

    lines: list[OcrLine] = []
    for text, baseline, box in zip(SOURCE_LINES, baselines, boxes):
        draw.text((line_x, canvas_y + baseline), text, font=body_font, fill="#1B2A42", anchor="ls")
        x0, y0, x1, y1 = box
        margin = 2.0
        rect = (
            round((x0 - margin - canvas_x) / canvas_w, 6),
            round((y0 - margin - canvas_y) / canvas_h, 6),
            round((x1 - x0 + 2 * margin) / canvas_w, 6),
            round((y1 - y0 + 2 * margin) / canvas_h, 6),
        )
        lines.append(OcrLine(text=text, rect=rect, confidence=0.995))
    return image.convert("RGB"), lines


def render_overlay(app: QApplication, lines: list[OcrLine]):
    service = TranslationService(_DemoProvider())
    x, y, w, h = OVERLAY_LOGICAL
    config = AppConfig(
        model=MODEL,
        target_language="zh-CN",
        result_opacity=100,
        window_x=x,
        window_y=y,
        window_width=w,
        window_height=h,
    )
    overlay = TranslationOverlay(
        config,
        service,
        ocr_engine=_DemoOcr(lines),
        capture_fn=lambda: QImage(32, 32, QImage.Format.Format_RGB32),
        scan_interval_ms=1_000_000,
        retry_interval_ms=1_000_000,
        ocr_error_interval_ms=1_000_000,
    )
    overlay.show_window()
    _pump(
        app,
        lambda: bool(overlay._blocks)
        and all(block.status == "done" for block in overlay._blocks),
        8.0,
    )
    _pump(app, lambda: False, 0.08)
    print(
        "overlay:",
        overlay._status_text,
        "| blocks:",
        [(block.source, block.translation) for block in overlay._blocks],
    )
    pixmap = overlay.grab()
    qimage = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    buffer = bytes(qimage.constBits())
    image = Image.frombytes(
        "RGBA",
        (qimage.width(), qimage.height()),
        buffer,
    )
    overlay.shutdown()
    service.cancel()
    overlay.deleteLater()
    _pump(app, lambda: False, 0.08)
    return image


def render_settings(app: QApplication) -> Image.Image:
    dialog = SettingsDialog(AppConfig(model=""))
    dialog._probe_started = True  # deterministic demo model list, no live probe
    dialog.show()
    _pump(app, lambda: False, 0.10)
    dialog._on_probe_finished(dialog._probe_id, DEMO_MODELS, "")
    _pump(app, lambda: False, 0.10)
    pixmap = dialog.grab()
    qimage = pixmap.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    buffer = bytes(qimage.constBits())
    image = Image.frombytes("RGBA", (qimage.width(), qimage.height()), buffer)
    dialog.close()
    dialog.deleteLater()
    _pump(app, lambda: False, 0.06)
    return image


def main() -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)

    article, lines = build_article_and_ocr_lines()
    overlay_image = render_overlay(app, lines)
    target_size = (round(OVERLAY_LOGICAL[2] * SCALE), round(OVERLAY_LOGICAL[3] * SCALE))
    if overlay_image.size != target_size:
        overlay_image = overlay_image.resize(target_size, Image.Resampling.LANCZOS)
    article = article.convert("RGBA")
    article.alpha_composite(overlay_image, (round(OVERLAY_LOGICAL[0] * SCALE), round(OVERLAY_LOGICAL[1] * SCALE)))
    article.convert("RGB").save(DOCS / "screenshot.png", format="PNG", optimize=True)
    print("screenshot.png", article.size)

    settings_image = render_settings(app)
    canvas_size = (1120, 1260)
    backdrop = _glow_backdrop(canvas_size)
    x = (canvas_size[0] - settings_image.width) // 2
    y = (canvas_size[1] - settings_image.height) // 2
    backdrop.alpha_composite(settings_image, (x, y))
    backdrop.convert("RGB").save(DOCS / "settings.png", format="PNG", optimize=True)
    print("settings.png", canvas_size, "from", settings_image.size)


if __name__ == "__main__":
    main()
