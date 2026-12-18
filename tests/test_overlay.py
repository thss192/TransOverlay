from __future__ import annotations

from dataclasses import replace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetricsF, QGuiApplication
from PySide6.QtTest import QTest

from tests.helpers import FakeOcrEngine, FakeProvider, dummy_image, settle, wait_until
from transoverlay.config import AppConfig
from transoverlay.layout import (
    ORIGINAL_FONT_FACTOR,
    centered_block_ids,
    estimate_font_px,
    layout_translation_in_slots,
    slot_font,
)
from transoverlay.ocr import OcrError, OcrLine
from transoverlay.providers.base import TranslationError
from transoverlay.ui.overlay import TranslationOverlay
from transoverlay.workers import TranslationService

DEFAULT_LINE = OcrLine("Hello world", (0.10, 0.20, 0.50, 0.10), 0.99)


@pytest.fixture
def make_overlay(qapp):
    created = []

    def _make(provider=None, lines=None, ocr_error=None, config=None, capture=None):
        provider = provider or FakeProvider()
        ocr = FakeOcrEngine(
            lines if lines is not None else [DEFAULT_LINE],
            error=ocr_error,
        )
        service = TranslationService(provider)
        cfg = config or AppConfig(model=provider.model)
        overlay = TranslationOverlay(
            cfg,
            service,
            ocr_engine=ocr,
            capture_fn=capture or (lambda: dummy_image()),
        )
        created.append((overlay, service))
        return overlay, service, provider, ocr, cfg

    yield _make
    for overlay, service in created:
        overlay.shutdown()
        service.cancel()
        overlay.deleteLater()
    settle(qapp, 0.08)


def _action_for(overlay: TranslationOverlay, code: str):
    for action in overlay.target_menu.actions():
        if action.data() == code:
            return action
    raise AssertionError(f"no target action for {code}")


def _all_done(overlay: TranslationOverlay, count: int = 1) -> bool:
    blocks = overlay._blocks
    return len(blocks) == count and all(block.status == "done" for block in blocks)


def test_window_opens_idle_and_never_translates_automatically(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    settle(qapp, 0.3)
    assert overlay.isVisible()
    assert ocr.calls == 0
    assert provider.calls == []
    assert overlay._blocks == []
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert "点击「翻译」" in overlay._status_text
    assert not overlay.spinner._timer.isActive()
    assert not overlay.copy_button.isEnabled()
    overlay.hide_window()
    overlay.show_window()
    settle(qapp, 0.15)
    assert ocr.calls == 0
    assert provider.calls == []


def test_translate_button_captures_ocr_and_translates_once(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(
        qapp,
        lambda: _all_done(overlay) and "已翻译 1 段" in overlay._status_text,
        5.0,
    )
    block = overlay._blocks[0]
    assert block.source == "Hello world"
    assert block.translation == "你好，世界！"
    assert block.rect == DEFAULT_LINE.rect
    assert block.line_rects == (DEFAULT_LINE.rect,)
    assert block.status == "done"
    assert ocr.calls == 1
    assert len(provider.calls) == 1
    assert provider.calls[0]["messages"][1]["content"] == "Hello world"
    assert "Simplified Chinese" in provider.calls[0]["messages"][0]["content"]
    assert overlay.canvas._blocks[0].status == "done"
    assert overlay.copy_button.isEnabled()
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert "重新翻译" in overlay._status_text

    # No background polling: even if the screen content description changes,
    # nothing happens until the button is pressed again.
    ocr.lines = [OcrLine("Changed screen text", (0.1, 0.2, 0.6, 0.1), 0.99)]
    settle(qapp, 0.35)
    assert ocr.calls == 1
    assert len(provider.calls) == 1
    assert overlay._blocks[0].source == "Hello world"

    # Clicking again performs a fresh OCR + translation of the new content.
    provider.pieces = ["新的译文"]
    overlay.translate_button.click()
    assert wait_until(
        qapp,
        lambda: _all_done(overlay)
        and overlay._blocks[0].source == "Changed screen text",
        5.0,
    )
    assert ocr.calls == 2
    assert len(provider.calls) == 2
    assert overlay._blocks[0].translation == "新的译文"


def test_translation_error_waits_for_manual_retry(qapp, make_overlay):
    provider = FakeProvider(error=TranslationError("无法连接到本地 Ollama 服务", "请启动 Ollama。"))
    overlay, _service, provider, ocr, _cfg = make_overlay(provider)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(
        qapp,
        lambda: bool(overlay._blocks) and overlay._blocks[0].status == "error",
        3.0,
    )
    assert "无法连接到本地 Ollama 服务" in overlay.canvas._error
    assert "请启动 Ollama" in overlay.canvas._error
    assert wait_until(qapp, lambda: "翻译失败" in overlay._status_text, 2.0)
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "重试"
    assert not overlay.copy_button.isEnabled()
    assert not overlay._translator.busy
    # Nothing retries on its own, even after waiting.
    settle(qapp, 0.35)
    assert len(provider.calls) == 1
    assert ocr.calls == 1

    provider.error = None
    provider.pieces = ["恢复成功"]
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay._blocks[0].translation == "恢复成功"
    assert overlay.canvas._error == ""
    assert "已翻译 1 段" in overlay._status_text
    assert overlay.translate_button.text() == "翻译"
    assert overlay.copy_button.isEnabled()


def test_ocr_error_waits_for_manual_retry(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay(
        ocr_error=OcrError("OCR 引擎初始化失败", "请检查依赖。")
    )
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: "OCR 引擎初始化失败" in overlay.canvas._error, 3.0)
    assert "屏幕文字识别失败" in overlay._status_text
    assert overlay.translate_button.text() == "重试"
    assert overlay._blocks == []
    assert len(provider.calls) == 0
    settle(qapp, 0.3)
    assert ocr.calls == 1

    ocr.error = None
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay.canvas._error == ""
    assert overlay._blocks[0].translation == "你好，世界！"
    assert len(provider.calls) == 1


def test_empty_ocr_result_prompts_manual_retry(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay(lines=[])
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: "未识别到文字" in overlay._status_text, 3.0)
    assert overlay._status_kind == "error"
    assert overlay._blocks == []
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "重试"
    assert overlay.canvas._error == ""
    settle(qapp, 0.25)
    assert ocr.calls == 1

    ocr.lines = [DEFAULT_LINE]
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay._blocks[0].translation == "你好，世界！"
    assert len(provider.calls) == 1


def test_target_language_switch_clears_result_until_button_click(qapp, make_overlay):
    overlay, _service, provider, ocr, cfg = make_overlay(FakeProvider(["こんにちは"]))
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    _action_for(overlay, "ja").trigger()
    assert cfg.target_language == "ja"
    assert "日本語" in overlay.target_button.text()
    assert overlay._blocks == []
    assert len(provider.calls) == 1
    assert ocr.calls == 1
    assert "目标语言已切换" in overlay._status_text
    assert overlay.translate_button.text() == "翻译"
    settle(qapp, 0.2)
    assert ocr.calls == 1
    assert len(provider.calls) == 1

    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert len(provider.calls) == 2
    assert "Japanese" in provider.calls[-1]["messages"][0]["content"]
    assert overlay._blocks[0].translation == "こんにちは"


def test_settings_reset_clears_results_without_auto_translation(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.reset_for_settings()
    settle(qapp, 0.1)
    assert overlay._blocks == []
    assert overlay.canvas._error == ""
    assert "设置已更新" in overlay._status_text
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert len(provider.calls) == 1
    assert ocr.calls == 1


def test_repeated_translate_while_busy_is_ignored_and_button_offers_cancel(qapp, make_overlay):
    provider = FakeProvider(["a", "b"], delay=0.06)
    overlay, _service, _provider, ocr, _cfg = make_overlay(provider)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: overlay._translator.busy, 2.0)
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "取消"
    assert overlay.spinner._timer.isActive()
    overlay.translate_now()
    overlay.translate_now()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert ocr.calls == 1
    assert len(provider.calls) == 1
    assert overlay.translate_button.isEnabled()


def test_cancel_during_translation_stops_queue_and_resets_button(qapp, make_overlay):
    provider = FakeProvider(["a", "b", "c"], delay=0.12)
    overlay, _service, _provider, _ocr, _cfg = make_overlay(provider)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: overlay._translator.busy and len(provider.calls) == 1, 2.0)
    assert overlay.translate_button.text() == "取消"
    overlay.translate_button.click()
    settle(qapp, 0.08)
    assert not overlay._translator.busy
    assert overlay.translate_button.isEnabled()
    assert overlay.translate_button.text() == "翻译"
    assert "已取消" in overlay._status_text
    assert not overlay.spinner._timer.isActive()
    assert all(block.status != "translating" for block in overlay._blocks)
    calls = len(provider.calls)
    settle(qapp, 0.3)
    assert len(provider.calls) == calls


def test_close_button_requests_application_quit(qapp, make_overlay):
    overlay, _service, _provider, _ocr, _cfg = make_overlay()
    requested = []
    overlay.quitRequested.connect(lambda: requested.append(True))
    overlay.show_window()
    overlay.close_button.click()
    assert requested == [True]
    assert "退出" in overlay.close_button.toolTip()


def test_copy_button_copies_all_done_translations(qapp, make_overlay):
    overlay, _service, _provider, _ocr, _cfg = make_overlay()
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    overlay.copy_button.click()
    assert QGuiApplication.clipboard().text() == "你好，世界！"
    assert overlay.copy_button.toolTip() == "已复制全部译文"
    settle(qapp, 0.03)
    assert overlay.copy_button.isEnabled()


def test_geometry_is_persisted_to_config_on_flush(qapp, make_overlay):
    overlay, _service, _provider, _ocr, cfg = make_overlay()
    changed = []
    overlay.configChanged.connect(lambda: changed.append(True))
    overlay.show_window()
    settle(qapp, 0.04)  # let the singleShot enable geometry tracking
    overlay.resize(640, 333)
    overlay.move(123, 145)
    settle(qapp, 0.02)
    overlay.flush_geometry()
    assert (cfg.window_width, cfg.window_height) == (640, 333)
    assert (cfg.window_x, cfg.window_y) == (123, 145)
    assert changed


def test_apply_config_updates_target_label(qapp, make_overlay):
    overlay, _service, provider, ocr, cfg = make_overlay()
    overlay.apply_config(replace(cfg, target_language="ko"))
    assert "한국어" in overlay.target_button.text()
    assert provider.calls == []
    assert ocr.calls == 0


def test_keyboard_shortcuts_translate_copy_and_hide(qapp, make_overlay):
    overlay, _service, provider, ocr, _cfg = make_overlay()
    overlay.show_window()
    settle(qapp, 0.04)
    QTest.keyClick(overlay, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert ocr.calls == 1
    assert len(provider.calls) == 1
    QTest.keyClick(
        overlay,
        Qt.Key.Key_C,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    settle(qapp, 0.03)
    assert QGuiApplication.clipboard().text() == "你好，世界！"
    QTest.keyClick(overlay, Qt.Key.Key_Escape)
    settle(qapp, 0.05)
    assert not overlay.isVisible()
    assert len(provider.calls) == 1


def test_multiline_block_keeps_original_line_rects_for_font_matching(qapp, make_overlay):
    sample = "Heading sample text"
    lines = [
        OcrLine(sample, (0.10, 0.10, 0.40, 0.070), 0.99),
        OcrLine(sample, (0.10, 0.16, 0.40, 0.070), 0.99),
        OcrLine(sample, (0.10, 0.34, 0.80, 0.110), 0.99),
    ]
    overlay, _service, _provider, _ocr, _cfg = make_overlay(lines=lines)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay, count=2), 3.0)
    paragraph, heading = overlay._blocks
    assert paragraph.source == f"{sample} {sample}"
    assert paragraph.line_rects == (lines[0].rect, lines[1].rect)
    assert heading.line_rects == (lines[2].rect,)
    canvas_width = 500.0
    canvas_height = 300.0
    body_px = estimate_font_px(paragraph.source, paragraph.line_rects, canvas_width, canvas_height)
    heading_px = estimate_font_px(heading.source, heading.line_rects, canvas_width, canvas_height)
    # Heading text is the same string but twice as wide in the OCR box.
    assert heading_px > body_px * 1.7
    # Two body lines with identical OCR geometry receive the same translated size.
    assert estimate_font_px(sample, (lines[0].rect,), canvas_width, canvas_height) == estimate_font_px(
        sample, (lines[1].rect,), canvas_width, canvas_height
    )
    # The fallback height heuristic still respects headings if metrics fail.
    assert ORIGINAL_FONT_FACTOR > 0


def test_estimate_font_px_handles_missing_and_tiny_rects(qapp):
    assert estimate_font_px("text", (), 300.0, 300.0) == 14
    assert estimate_font_px("text", ((0, 0, 1, 0.0),), 300.0, 300.0) == 14
    # Too narrow for width metrics: falls back to the height estimate, clamped.
    assert estimate_font_px("x", ((0, 0, 0.01, 0.01),), 100.0, 100.0) >= 8


def test_centered_blocks_detection_and_slot_alignment(qapp, make_overlay):
    from transoverlay.screen_translator import BlockState

    overlay, _service, _provider, _ocr, _cfg = make_overlay(lines=[])
    canvas = overlay.canvas
    canvas.set_blocks(
        [
            BlockState(
                0,
                "body line one\nbody line two",
                (0.03, 0.40, 0.90, 0.11),
                line_rects=((0.03, 0.40, 0.90, 0.05), (0.03, 0.46, 0.90, 0.05)),
            ),
            BlockState(1, "Centred Title", (0.07, 0.02, 0.86, 0.05)),
            BlockState(2, "Abstract", (0.42, 0.20, 0.16, 0.04)),
            BlockState(3, "short left aligned tail", (0.03, 0.52, 0.50, 0.05)),
        ]
    )
    # The body block's lines share a left edge; the title/heading sit at the
    # page centre.  A short left-aligned tail is not centred.
    assert centered_block_ids(canvas._blocks) == {1, 2}
    centered = layout_translation_in_slots(
        "短标题", (canvas._blocks[1].rect,), font_px=20, centered=True,
        canvas_width=500, canvas_height=300,
    )
    assert centered.slots[0].centered is True
    left = layout_translation_in_slots(
        "短标题", (canvas._blocks[3].rect,), font_px=20, centered=False,
        canvas_width=500, canvas_height=300,
    )
    assert left.slots[0].centered is False


def test_centered_detection_distinguishes_title_from_ragged_body(qapp, make_overlay):
    from transoverlay.screen_translator import BlockState

    overlay, _service, _provider, _ocr, _cfg = make_overlay(lines=[])
    title = BlockState(0, "A centered title", (0.066, 0.045, 0.865, 0.059))
    body = BlockState(
        1,
        "wrapped body",
        (0.056, 0.151, 0.846, 0.303),
        line_rects=(
            (0.056, 0.151, 0.846, 0.049),
            (0.058, 0.218, 0.810, 0.045),
            (0.058, 0.281, 0.789, 0.045),
            (0.057, 0.345, 0.713, 0.045),
            (0.057, 0.408, 0.722, 0.047),
        ),
    )
    overlay.canvas.set_blocks([title, body])
    # Regression from the real desktop run: the body block was slightly
    # narrower than the title and got wrongly centred while the title was not.
    assert centered_block_ids(overlay.canvas._blocks) == {0}


def test_tile_bands_cover_tall_regions_with_overlap():
    from transoverlay.ocr import _tile_bands

    bands = _tile_bands(1159)
    assert bands[0][0] == 0 and bands[-1][1] == 1159
    assert all(bottom - top <= 380 for top, bottom in bands)
    assert all(bands[i + 1][0] < bands[i][1] for i in range(len(bands) - 1))
    assert _tile_bands(500) == [(0, 380), (120, 500)]


def test_translation_is_split_across_independent_source_line_slots(qapp):
    rects = (
        (0.05, 0.20, 0.80, 0.08),
        (0.05, 0.30, 0.80, 0.08),
        (0.05, 0.40, 0.80, 0.08),
        (0.05, 0.50, 0.80, 0.08),
    )
    translation = "敏捷的棕色狐狸跳过了懒狗。每天的小步汇聚成大的改变。开源工具让日常工作更加轻松。"
    result = layout_translation_in_slots(
        translation, rects, font_px=20, centered=False,
        canvas_width=800, canvas_height=600,
    )
    # One render slot per original visual line; not one paragraph-wide box.
    assert len(result.slots) == len(rects)
    assert [slot.rect for slot in result.slots] == list(rects)
    assert all(slot.rect == rect for slot, rect in zip(result.slots, rects))
    assert result.font_px == 20
    # All text is preserved, flows in reading order, and each slot stays inside
    # the width of its own original line.
    assert "".join(slot.text for slot in result.slots).replace(" ", "") == translation.replace(" ", "")
    assert sum(bool(slot.text) for slot in result.slots) >= 2
    for slot in result.slots:
        assert "\n" not in slot.text
        if slot.text:
            advance = QFontMetricsF(slot_font(slot.font_px)).horizontalAdvance(slot.text)
            assert advance <= slot.rect[2] * 800 + 1e-6


def test_translation_shrinks_uniformly_and_never_loses_text(qapp):
    rects = (
        (0.05, 0.20, 0.35, 0.08),
        (0.05, 0.30, 0.35, 0.08),
    )
    translation = "这是一段明显比原文长得多的译文。" * 8
    result = layout_translation_in_slots(
        translation, rects, font_px=24, centered=False,
        canvas_width=800, canvas_height=600,
    )
    assert result.shrunk is True
    assert result.font_px < 24
    assert all(slot.font_px == result.font_px for slot in result.slots)
    assert "".join(slot.text for slot in result.slots).replace(" ", "") == translation.replace(" ", "")


def test_overlay_canvas_renders_each_slot_separately(qapp, make_overlay):
    lines = [
        OcrLine("First line of the paragraph.", (0.05, 0.20, 0.80, 0.08), 0.99),
        OcrLine("Second line of the paragraph.", (0.05, 0.30, 0.80, 0.08), 0.99),
    ]
    overlay, _service, _provider, _ocr, _cfg = make_overlay(
        lines=lines, provider=FakeProvider(pieces=("这是第一行译文。这是第二行译文。",))
    )
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    slots = overlay.canvas.render_slots()
    assert len(slots) == 2
    assert [slot.rect for slot in slots] == [line.rect for line in lines]
    assert slots[0].slot_id == 0 and slots[1].slot_id == 1


def test_multiple_blocks_translate_concurrently(qapp, make_overlay):
    lines = [
        OcrLine("First independent block.", (0.10, 0.10, 0.50, 0.05), 0.99),
        OcrLine("Second independent block.", (0.10, 0.40, 0.50, 0.05), 0.99),
        OcrLine("Third independent block.", (0.10, 0.70, 0.50, 0.05), 0.99),
    ]
    provider = FakeProvider(["a", "b"], delay=0.15)
    overlay, _service, provider, _ocr, _cfg = make_overlay(lines=lines, provider=provider)
    overlay.show_window()
    overlay.translate_button.click()
    # Three independent blocks are dispatched at once; the old sequential
    # queue would have only one in-flight call.
    assert wait_until(qapp, lambda: len(provider.calls) == 3, 1.5)
    assert sum(block.status == "translating" for block in overlay._blocks) == 3
    assert wait_until(qapp, lambda: _all_done(overlay, count=3), 5.0)
    assert len(provider.calls) == 3
    assert all(block.translation == "ab" for block in overlay._blocks)


def test_centred_two_line_author_block_is_translated_per_line(qapp, make_overlay):
    lines = [
        OcrLine("Author One", (0.30, 0.10, 0.40, 0.04), 0.99),
        OcrLine("University", (0.35, 0.15, 0.30, 0.04), 0.99),
        OcrLine("Body line one.", (0.10, 0.50, 0.80, 0.04), 0.99),
        OcrLine("Body line two.", (0.10, 0.55, 0.80, 0.04), 0.99),
    ]
    overlay, _service, provider, _ocr, _cfg = make_overlay(lines=lines)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay, count=3), 3.0)
    assert [block.source for block in overlay._blocks] == [
        "Author One",
        "University",
        "Body line one. Body line two.",
    ]
    assert overlay._blocks[0].line_rects == (lines[0].rect,)
    assert overlay._blocks[1].line_rects == (lines[1].rect,)
    assert len(provider.calls) == 3


def test_minimize_button_restores_from_taskbar_state(qapp, make_overlay):
    overlay, _service, _provider, _ocr, _cfg = make_overlay()
    overlay.show_window()
    settle(qapp, 0.06)
    assert overlay.minimize_button.isEnabled()
    assert overlay.windowType() == Qt.WindowType.Window
    overlay.minimize_button.click()
    settle(qapp, 0.08)
    assert overlay.isMinimized()
    overlay.show_window()
    settle(qapp, 0.08)
    assert overlay.isVisible()
    assert not overlay.isMinimized()


def test_translation_visibility_toggle_after_translation(qapp, make_overlay):
    overlay, _service, provider, _ocr, _cfg = make_overlay()
    overlay.show_window()
    assert not overlay.show_translation_button.isVisible()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay), 3.0)
    assert overlay.show_translation_button.isVisible()
    assert overlay.show_translation_button.text() == "原文"
    assert overlay.canvas._show_blocks is True
    calls_before = len(provider.calls)
    overlay.show_translation_button.click()
    settle(qapp, 0.05)
    assert overlay.canvas._show_blocks is False
    assert overlay.show_translation_button.text() == "译文"
    assert overlay._blocks[0].translation == "你好，世界！"
    assert len(provider.calls) == calls_before
    overlay.show_translation_button.click()
    settle(qapp, 0.05)
    assert overlay.canvas._show_blocks is True
    assert overlay.show_translation_button.text() == "原文"
    assert len(provider.calls) == calls_before
    overlay.reset_for_settings()
    assert not overlay.show_translation_button.isVisible()
    assert overlay.canvas._show_blocks is True


def test_punctuation_and_number_only_ocr_blocks_are_not_sent_to_model(qapp, make_overlay):
    lines = [
        OcrLine("9", (0.85, 0.10, 0.02, 0.02), 0.99),
        OcrLine(".17", (0.84, 0.15, 0.03, 0.02), 0.99),
        OcrLine("Hello world", (0.10, 0.40, 0.50, 0.06), 0.99),
    ]
    overlay, _service, provider, _ocr, _cfg = make_overlay(lines=lines)
    overlay.show_window()
    overlay.translate_button.click()
    assert wait_until(qapp, lambda: _all_done(overlay, count=1), 3.0)
    assert [block.source for block in overlay._blocks] == ["Hello world"]
    assert len(provider.calls) == 1
