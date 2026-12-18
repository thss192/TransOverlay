"""Automatic OCR → local-LLM translation loop for a screen region.

The overlay window supplies a ``capture_fn`` returning a QImage of the screen
*behind* the floating window.  This QObject runs OCR in a daemon thread, groups
text lines into paragraph blocks, translates new/changed blocks sequentially
through :class:`TranslationService`, and republishes immutable snapshots for
the canvas to paint.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage

from .ocr import OcrBlock, OcrError, group_lines_into_blocks
from .workers import TranslationService

logger = logging.getLogger(__name__)

SCAN_INTERVAL_MS = 900
RETRY_INTERVAL_MS = 4000
OCR_ERROR_INTERVAL_MS = 4500
RECT_TOLERANCE = 0.008


@dataclass
class BlockState:
    block_id: int
    source: str
    rect: tuple[float, float, float, float]  # normalised left, top, width, height
    translation: str = ""
    status: str = "pending"  # pending | translating | done | error
    error: str = ""
    confidence: float = 0.0


def _rect_close(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return max(abs(x - y) for x, y in zip(a, b)) <= RECT_TOLERANCE


def _same_layout(states: list[BlockState], blocks: list[OcrBlock]) -> bool:
    if len(states) != len(blocks):
        return False
    for state, block in zip(states, blocks):
        if state.source != block.text.strip() or not _rect_close(state.rect, block.rect):
            return False
    return True


class AutoTranslator(QObject):
    """Continuously reads the screen area and keeps translations in sync."""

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
        scan_interval_ms: int = SCAN_INTERVAL_MS,
        retry_interval_ms: int = RETRY_INTERVAL_MS,
        ocr_error_interval_ms: int = OCR_ERROR_INTERVAL_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._ocr_engine = ocr_engine
        self._capture_fn = capture_fn
        self._target_code = target_code
        self._max_block_chars = max(50, int(max_block_chars))
        self._scan_interval_ms = int(scan_interval_ms)
        self._retry_interval_ms = int(retry_interval_ms)
        self._ocr_error_interval_ms = int(ocr_error_interval_ms)

        self._running = False
        self._paused = False
        self._scan_token = 0
        self._scan_pending = False
        self._active_rid: int | None = None
        self._active_block: int | None = None
        self._active_source = ""
        self._draft = ""
        self._queue: list[int] = []
        self._blocks: list[BlockState] = []

        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._on_scan_timeout)

        self._ocr_done.connect(self._on_ocr_done)
        service.meta.connect(self._on_service_meta)
        service.delta.connect(self._on_service_delta)
        service.succeeded.connect(self._on_service_succeeded)
        service.failed.connect(self._on_service_failed)
        service.cancelled.connect(self._on_service_cancelled)

    # ------------------------------------------------------------------ public
    @property
    def running(self) -> bool:
        return self._running

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def blocks(self) -> list[BlockState]:
        return list(self._blocks)

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._paused = False
        self._emit_status("正在启动屏幕识别…", "busy")
        self._schedule_scan(0)

    def stop(self) -> None:
        self._running = False
        self._scan_timer.stop()
        self._scan_token += 1
        self._scan_pending = False
        if self._active_rid is not None:
            self._active_rid = None
            self._active_block = None
            self._service.cancel()
        self._queue = []
        self._draft = ""

    def set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if paused == self._paused:
            return
        self._paused = paused
        if paused:
            self._scan_timer.stop()
            self._scan_token += 1  # ignore an OCR job already in flight
            self._scan_pending = False
            if self._active_rid is None:
                self._emit_status("已暂停扫描", "idle")
        elif self._running:
            self._schedule_scan(0)

    def set_target_code(self, code: str, retranslate: bool = True) -> None:
        if code == self._target_code:
            return
        self._target_code = code
        if retranslate:
            self.retranslate_all()

    def retranslate_all(self) -> None:
        """Forget cached translations and immediately redo every block."""
        self._scan_timer.stop()
        self._scan_token += 1
        self._scan_pending = False
        if self._active_rid is not None:
            self._active_rid = None
            self._active_block = None
            self._service.cancel()
        self._draft = ""
        if not self._blocks:
            self._emit_error("")
            if self._running and not self._paused:
                self._schedule_scan(0)
            return
        for block in self._blocks:
            block.status = "pending"
            block.translation = ""
            block.error = ""
        self._queue = list(range(len(self._blocks)))
        self._emit_blocks()
        self._emit_error("")
        self._pump_translation_queue()

    # --------------------------------------------------------------- scheduling
    def _schedule_scan(self, delay_ms: int) -> None:
        if not self._running or self._paused:
            return
        self._scan_timer.start(max(0, int(delay_ms)))

    def _on_scan_timeout(self) -> None:
        if not self._running or self._paused:
            return
        if self._active_rid is not None or self._scan_pending:
            return
        try:
            image = self._capture_fn()
        except Exception:
            logger.exception("Screen capture callable failed")
            image = None
        if image is None or image.isNull():
            self._emit_error("无法截取屏幕区域，请确认窗口可见后重试。")
            self._emit_status("屏幕截取失败，稍后重试", "error")
            self._schedule_scan(self._ocr_error_interval_ms)
            return
        self._scan_token += 1
        token = self._scan_token
        self._scan_pending = True
        self._emit_status("正在识别窗口背面的屏幕文字…", "busy")
        threading.Thread(
            target=self._ocr_job,
            args=(token, image),
            name="TransOverlayOCR",
            daemon=True,
        ).start()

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
        if token != self._scan_token or not self._running:
            return
        self._scan_pending = False
        if error:
            self._emit_error(error)
            self._emit_status("屏幕文字识别失败，稍后重试", "error")
            self._schedule_scan(self._ocr_error_interval_ms)
            return
        self._apply_ocr_blocks(list(blocks))

    # --------------------------------------------------------------- OCR result
    def _apply_ocr_blocks(self, blocks: list[OcrBlock]) -> None:
        if not blocks:
            if self._blocks:
                if self._active_rid is not None:
                    self._active_rid = None
                    self._active_block = None
                    self._service.cancel()
                self._queue = []
                self._blocks = []
                self._emit_blocks()
            self._emit_error("")
            self._emit_status("未识别到文字 · 把窗口移到要翻译的内容上方", "idle")
            self._schedule_scan(self._scan_interval_ms)
            return

        if _same_layout(self._blocks, blocks) and self._active_rid is None:
            retryable = [
                index
                for index, state in enumerate(self._blocks)
                if state.status in ("pending", "error")
            ]
            if retryable:
                self._queue = retryable
                for index in retryable:
                    self._blocks[index].status = "pending"
                    self._blocks[index].error = ""
                self._emit_blocks()
                self._pump_translation_queue()
                return
            if all(state.status == "done" for state in self._blocks):
                self._emit_error("")
                if self._paused:
                    self._emit_status("已暂停扫描", "idle")
                else:
                    self._emit_status(
                        f"已自动翻译 {len(self._blocks)} 段 · 持续监测中", "ok"
                    )
                self._schedule_scan(self._scan_interval_ms)
            return

        # The visible text or its layout changed: replace the blocks.  Finished
        # translations are reused when the exact source text is still present.
        if self._active_rid is not None:
            self._active_rid = None
            self._active_block = None
            self._service.cancel()
        self._draft = ""
        reusable: dict[str, list[str]] = {}
        for old in self._blocks:
            if old.status == "done" and old.translation:
                reusable.setdefault(old.source, []).append(old.translation)

        new_states: list[BlockState] = []
        for index, block in enumerate(blocks):
            source = block.text.strip()
            if len(source) > self._max_block_chars:
                source = source[: self._max_block_chars].rstrip()
            state = BlockState(
                block_id=index,
                source=source,
                rect=block.rect,
                confidence=block.confidence,
            )
            bucket = reusable.get(source)
            if bucket:
                state.translation = bucket.pop(0)
                state.status = "done"
            new_states.append(state)
        self._blocks = new_states
        self._queue = [index for index, state in enumerate(self._blocks) if state.status == "pending"]
        self._emit_blocks()
        self._emit_error("")
        if self._queue:
            self._pump_translation_queue()
        else:
            if not self._paused:
                self._emit_status(f"已自动翻译 {len(self._blocks)} 段 · 持续监测中", "ok")
            self._schedule_scan(self._scan_interval_ms)

    # ------------------------------------------------------------ translation
    def _pump_translation_queue(self) -> None:
        if self._active_rid is not None:
            return
        while self._queue:
            index = self._queue.pop(0)
            if index < 0 or index >= len(self._blocks):
                continue
            block = self._blocks[index]
            if block.status == "done" and block.translation:
                continue
            block.status = "translating"
            block.translation = ""
            block.error = ""
            self._draft = ""
            self._active_block = index
            self._active_source = block.source
            self._emit_blocks()
            self._emit_error("")
            self._emit_status(
                f"正在翻译第 {index + 1}/{len(self._blocks)} 段…", "busy"
            )
            self._active_rid = self._service.translate(block.source, self._target_code)
            return

        done_count = sum(1 for block in self._blocks if block.status == "done")
        if self._blocks and done_count == len(self._blocks):
            if self._paused:
                self._emit_status("已暂停扫描", "idle")
            else:
                self._emit_status(f"已自动翻译 {done_count} 段 · 持续监测中", "ok")
            self._schedule_scan(self._scan_interval_ms)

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
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            block.status = "error"
            block.translation = ""
            block.error = message
        self._emit_blocks()
        self._emit_error(f"{message}：{hint}" if hint else message)
        self._emit_status("翻译失败，稍后自动重试", "error")
        self._schedule_scan(self._retry_interval_ms)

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

    # ----------------------------------------------------------------- emitters
    def _emit_blocks(self) -> None:
        self.blocksChanged.emit([replace(block) for block in self._blocks])

    def _emit_status(self, text: str, kind: str) -> None:
        self.statusChanged.emit(text, kind)

    def _emit_error(self, text: str) -> None:
        self.errorChanged.emit(text)
