"""Button-triggered OCR → local-LLM translation for a screen region.

Nothing happens in the background.  Each call to :meth:`ScreenTranslator.translate_now`
captures the screen behind the floating window once, runs OCR in a daemon
thread, groups OCR lines into paragraph blocks, translates those blocks
sequentially through :class:`TranslationService`, and republishes immutable
block snapshots for the canvas to paint.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .ocr import OcrBlock, OcrError, group_lines_into_blocks
from .workers import TranslationService

logger = logging.getLogger(__name__)


@dataclass
class BlockState:
    block_id: int
    source: str
    rect: tuple[float, float, float, float]  # normalised left, top, width, height
    translation: str = ""
    status: str = "pending"  # pending | translating | done | error
    error: str = ""
    confidence: float = 0.0
    line_rects: tuple[tuple[float, float, float, float], ...] = ()
    line_texts: tuple[str, ...] = ()


class ScreenTranslator(QObject):
    """One translation per button click; no timers, polling or auto retranslation."""

    blocksChanged = Signal(object)  # list[BlockState] snapshot
    statusChanged = Signal(str, str)  # text, kind: busy | ok | idle | error
    errorChanged = Signal(str)  # combined error message+hint, or "" when clear
    _ocr_done = Signal(int, object, float, str)  # token, blocks, elapsed_ms, error

    def __init__(
        self,
        service: TranslationService,
        ocr_engine,
        capture_fn: Callable[[], QImage | None],
        target_code: str = "auto",
        *,
        max_block_chars: int = 3000,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._ocr_engine = ocr_engine
        self._capture_fn = capture_fn
        self._target_code = target_code
        self._max_block_chars = max(50, int(max_block_chars))

        self._busy = False
        self._token = 0
        self._active_rid: int | None = None
        self._active_block: int | None = None
        self._active_source = ""
        self._draft = ""
        self._queue: list[int] = []
        self._blocks: list[BlockState] = []

        self._ocr_done.connect(self._on_ocr_done)
        service.meta.connect(self._on_service_meta)
        service.delta.connect(self._on_service_delta)
        service.succeeded.connect(self._on_service_succeeded)
        service.failed.connect(self._on_service_failed)
        service.cancelled.connect(self._on_service_cancelled)

    # ------------------------------------------------------------------ public
    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def blocks(self) -> list[BlockState]:
        return list(self._blocks)

    def set_target_code(self, code: str) -> None:
        self._target_code = code

    def translate_now(self) -> None:
        """Capture the screen behind the window once and translate what is there."""
        if self._busy:
            return
        self._emit_error("")
        if self._blocks:
            self._blocks = []
            self._emit_blocks()
        try:
            image = self._capture_fn()
        except Exception:
            logger.exception("Screen capture callable failed")
            image = None
        if image is None or image.isNull():
            self._set_busy(False)
            self._emit_error("无法截取屏幕区域，请确认悬浮窗可见后重试。")
            self._emit_status("屏幕截取失败 · 点击「重试」", "error")
            return
        self._token += 1
        token = self._token
        self._set_busy(True)
        self._emit_status("正在识别窗口背面的屏幕文字…", "busy")
        threading.Thread(
            target=self._ocr_job,
            args=(token, image),
            name="TransOverlayOCR",
            daemon=True,
        ).start()

    def cancel(self) -> None:
        """Cancel an in-flight capture/translation (used on reset or shutdown)."""
        self._token += 1
        self._queue = []
        self._draft = ""
        if self._active_rid is not None:
            self._active_rid = None
            self._active_block = None
            self._service.cancel()
        self._set_busy(False)

    def reset(self, message: str, kind: str = "idle") -> None:
        """Clear all rendered blocks and return to the idle prompt."""
        self.cancel()
        self._blocks = []
        self._emit_blocks()
        self._emit_error("")
        if message:
            self._emit_status(message, kind)

    # --------------------------------------------------------------------- OCR
    def _ocr_job(self, token: int, image: QImage) -> None:
        started = time.perf_counter()
        error = ""
        blocks: list[OcrBlock] = []
        try:
            lines = self._ocr_engine.recognize(image)
            blocks = group_lines_into_blocks(lines)
        except OcrError as exc:
            error = f"{exc.message} {exc.hint}".strip()
        except Exception:
            logger.exception("Unexpected OCR failure")
            error = "屏幕文字识别时发生意外错误，请查看日志。"
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        try:
            self._ocr_done.emit(token, blocks, elapsed_ms, error)
        except RuntimeError:
            pass  # object was destroyed while shutting down

    def _on_ocr_done(self, token: int, blocks, elapsed_ms: float, error: str) -> None:
        if token != self._token or not self._busy:
            return
        if error:
            self._set_busy(False)
            self._emit_error(error)
            self._emit_status("屏幕文字识别失败 · 点击「重试」", "error")
            return
        blocks = list(blocks)
        if not blocks:
            self._blocks = []
            self._emit_blocks()
            self._set_busy(False)
            self._emit_error("")
            self._emit_status("未识别到文字 · 调整窗口后点击「重试」", "error")
            return

        states: list[BlockState] = []
        for index, block in enumerate(blocks):
            source = block.text.strip()
            if len(source) > self._max_block_chars:
                source = source[: self._max_block_chars].rstrip()
            states.append(
                BlockState(
                    block_id=index,
                    source=source,
                    rect=block.rect,
                    confidence=block.confidence,
                    line_rects=block.line_rects,
                    line_texts=block.line_texts,
                )
            )
        self._blocks = states
        self._queue = list(range(len(states)))
        self._emit_blocks()
        self._emit_error("")
        self._pump_translation_queue()

    # ------------------------------------------------------------ translation
    def _pump_translation_queue(self) -> None:
        if self._active_rid is not None:
            return
        while self._queue:
            index = self._queue.pop(0)
            if index < 0 or index >= len(self._blocks):
                continue
            block = self._blocks[index]
            block.status = "translating"
            block.translation = ""
            block.error = ""
            self._draft = ""
            self._active_block = index
            self._active_source = block.source
            self._emit_blocks()
            self._emit_status(f"正在翻译第 {index + 1}/{len(self._blocks)} 段…", "busy")
            self._active_rid = self._service.translate(block.source, self._target_code)
            return

        self._set_busy(False)
        done_count = sum(1 for block in self._blocks if block.status == "done")
        if self._blocks and done_count == len(self._blocks):
            self._emit_status(
                f"已翻译 {done_count} 段 · 点击「翻译」可重新翻译", "ok"
            )

    def _on_service_meta(self, rid: int, model: str, target: str) -> None:
        if rid != self._active_rid or self._active_block is None:
            return
        self._emit_status(
            f"正在用 {model} 翻译第 {self._active_block + 1}/{len(self._blocks)} 段…",
            "busy",
        )

    def _on_service_delta(self, rid: int, piece: str) -> None:
        if rid != self._active_rid or self._active_block is None:
            return
        self._draft += piece
        if 0 <= self._active_block < len(self._blocks):
            self._blocks[self._active_block].translation = self._draft
            self._emit_blocks()

    def _on_service_succeeded(self, rid: int, elapsed: float) -> None:
        if rid != self._active_rid:
            return
        index = self._active_block
        final = self._draft.strip()
        self._active_rid = None
        self._active_block = None
        self._draft = ""
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            if block.source == self._active_source and final:
                block.translation = final
                block.status = "done"
                block.error = ""
        self._emit_blocks()
        self._pump_translation_queue()

    def _on_service_failed(self, rid: int, message: str, hint: str) -> None:
        if rid != self._active_rid:
            return
        index = self._active_block
        self._active_rid = None
        self._active_block = None
        self._draft = ""
        self._queue = []
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            block.status = "error"
            block.translation = ""
            block.error = message
        self._set_busy(False)
        self._emit_blocks()
        self._emit_error(f"{message}：{hint}" if hint else message)
        self._emit_status("翻译失败 · 点击「重试」", "error")

    def _on_service_cancelled(self, rid: int) -> None:
        if rid != self._active_rid:
            return
        index = self._active_block
        self._active_rid = None
        self._active_block = None
        self._draft = ""
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            if block.status == "translating":
                block.status = "pending"
                block.translation = ""
                self._emit_blocks()
        self._set_busy(False)
        self._emit_status("翻译已取消 · 点击「翻译」重新开始", "idle")

    # ----------------------------------------------------------------- emitters
    def _set_busy(self, busy: bool) -> None:
        self._busy = busy

    def _emit_blocks(self) -> None:
        self.blocksChanged.emit([replace(block) for block in self._blocks])

    def _emit_status(self, text: str, kind: str) -> None:
        self.statusChanged.emit(text, kind)

    def _emit_error(self, text: str) -> None:
        self.errorChanged.emit(text)
