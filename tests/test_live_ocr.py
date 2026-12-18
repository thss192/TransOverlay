"""Optional real OCR test (RapidOCR). Enable with TRANSOVERLAY_LIVE_OCR=1."""

from __future__ import annotations

import os

import pytest
from PySide6.QtGui import QImage

from transoverlay.ocr import RapidOcrEngine, group_lines_into_blocks

pytestmark = pytest.mark.skipif(
    os.environ.get("TRANSOVERLAY_LIVE_OCR") != "1",
    reason="set TRANSOVERLAY_LIVE_OCR=1 to run the real RapidOCR integration test",
)


def test_rapidocr_reads_rendered_english_and_chinese(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (900, 320), "#F7F9FC")
    draw = ImageDraw.Draw(image)
    font_path = r"C:\Windows\Fonts\msyh.ttc"
    if not os.path.exists(font_path):
        pytest.skip("Microsoft YaHei font is not available")
    font = ImageFont.truetype(font_path, 32)
    draw.text((40, 40), "Small steps every day add up to big changes.", font=font, fill="#101828")
    draw.text((40, 130), "本地模型正在识别屏幕上的文字。", font=font, fill="#101828")
    path = tmp_path / "text.png"
    image.save(path)

    lines = RapidOcrEngine().recognize(QImage(str(path)))
    assert len(lines) >= 2
    assert all(0.0 <= value <= 1.0 for line in lines for value in line.rect)
    blocks = group_lines_into_blocks(lines)
    assert len(blocks) == 2
    combined = "\n".join(block.text for block in blocks)
    assert "Small" in combined and "steps" in combined
    assert "本地模型" in combined and "屏幕" in combined
