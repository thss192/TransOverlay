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

from .layout import centered_block_ids
from .ocr import OcrBlock, OcrError, group_lines_into_blocks
from .textproc import has_translatable_text, prepare_translation_source
from .workers import TranslationService

logger = logging.getLogger(__name__)
MAX_CONCURRENT_TRANSLATIONS = 3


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
    _ocr_progress = Signal(int, str)  # token, stage text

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
        self._active: dict[int, int] = {}
        self._drafts: dict[int, str] = {}
        self._queue: list[int] = []
        self._blocks: list[BlockState] = []
        self._failed = False

        self._ocr_done.connect(self._on_ocr_done)
        self._ocr_progress.connect(self._on_ocr_progress)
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
        self._failed = False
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
        self._active = {}
        self._drafts = {}
        self._failed = False
        self._service.cancel()
        self._set_busy(False)
        changed = False
        for block in self._blocks:
            if block.status == "translating":
                # Stop in-flight/partial work; completed blocks stay visible.
                block.status = "pending"
                block.translation = ""
                block.error = ""
                changed = True
        if changed:
            self._emit_blocks()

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
            lines = self._ocr_engine.recognize(
                image, progress=lambda text: self._ocr_progress.emit(token, text)
            )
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

    def _on_ocr_progress(self, token: int, text: str) -> None:
        if token == self._token and self._busy:
            self._emit_status(text, "busy")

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
            source = prepare_translation_source(
                block.line_texts or block.text.splitlines()
            ).strip()
            if not has_translatable_text(source):
                # Page numbers, dot-leader runs and punctuation-only OCR
                # fragments are not translation units.  Sending a bare "9" or
                # ".17" can make a tiny model emit endless reference-number
                # lists; leave those original pixels untouched.
                continue
            if len(source) > self._max_block_chars:
                source = source[: self._max_block_chars].rstrip()
            states.append(
                BlockState(
                    block_id=len(states),
                    source=source,
                    rect=block.rect,
                    confidence=block.confidence,
                    line_rects=block.line_rects,
                    line_texts=block.line_texts,
                )
            )
        states = self._split_meta_lines(states)
        self._blocks = states
        self._queue = list(range(len(states)))
        self._failed = False
        self._emit_blocks()
        self._emit_error("")
        self._pump_translation_queue()

    def _split_meta_lines(self, states: list[BlockState]) -> list[BlockState]:
        """Treat the two lines of a centred author/affiliation block separately.

        Names and affiliations are independent layout lines: translating them
        in one paragraph and then splitting the result across two line slots
        breaks names and words at arbitrary places.  Each line becomes its own
        small translation unit; ordinary body paragraphs are untouched.
        """
        if not states:
            return states
        centered = centered_block_ids(states)
        result: list[BlockState] = []
        for state in states:
            if (
                state.block_id in centered
                and len(state.line_rects) == 2
                and len(state.line_texts) == 2
            ):
                for text, rect in zip(state.line_texts, state.line_rects):
                    piece = prepare_translation_source([text])[: self._max_block_chars].rstrip()
                    result.append(
                        BlockState(
                            block_id=len(result),
                            source=piece,
                            rect=rect,
                            confidence=state.confidence,
                            line_rects=(rect,),
                            line_texts=(text,),
                        )
                    )
                continue
            state.block_id = len(result)
            result.append(state)
        return result

    # ------------------------------------------------------------ translation
    def _pump_translation_queue(self) -> None:
        if self._failed:
            if not self._active:
                self._set_busy(False)
            return
        while self._queue and len(self._active) < MAX_CONCURRENT_TRANSLATIONS:
            index = self._queue.pop(0)
            if index < 0 or index >= len(self._blocks):
                continue
            block = self._blocks[index]
            block.status = "translating"
            block.translation = ""
            block.error = ""
            request_id = self._service.translate(
                block.source,
                self._target_code,
                replace_active=False,
                max_output_chars=max(160, min(4000, len(block.source) * 6 + 64)),
            )
            self._active[request_id] = index
            self._drafts[request_id] = ""

        if self._active:
            self._emit_blocks()
            done_count = sum(1 for block in self._blocks if block.status == "done")
            self._emit_status(
                f"正在翻译 {len(self._active)} 段 · 已完成 {done_count}/{len(self._blocks)} 段…",
                "busy",
            )
            return

        self._set_busy(False)
        done_count = sum(1 for block in self._blocks if block.status == "done")
        if self._blocks and done_count == len(self._blocks):
            self._emit_status(
                f"已翻译 {done_count} 段 · 点击「翻译」可重新翻译", "ok"
            )

    def _on_service_meta(self, rid: int, model: str, target: str) -> None:
        if rid not in self._active or self._failed:
            return
        done_count = sum(1 for block in self._blocks if block.status == "done")
        self._emit_status(
            f"正在用 {model} 翻译 {len(self._active)} 段 · 已完成 {done_count}/{len(self._blocks)} 段…",
            "busy",
        )

    def _on_service_delta(self, rid: int, piece: str) -> None:
        index = self._active.get(rid)
        if index is None:
            return
        self._drafts[rid] = self._drafts.get(rid, "") + piece
        if 0 <= index < len(self._blocks):
            self._blocks[index].translation = self._drafts[rid]
            self._emit_blocks()

    def _on_service_succeeded(self, rid: int, elapsed: float) -> None:
        index = self._active.pop(rid, None)
        if index is None:
            return
        final = self._drafts.pop(rid, "").strip()
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            if final:
                block.translation = final
                block.status = "done"
                block.error = ""
            else:
                block.status = "error"
                block.error = "模型没有返回译文"
        self._emit_blocks()
        if not self._failed:
            self._pump_translation_queue()

    def _on_service_failed(self, rid: int, message: str, hint: str) -> None:
        index = self._active.pop(rid, None)
        if index is None:
            return
        self._queue = []
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            block.status = "error"
            block.translation = ""
            block.error = message
        self._drafts.clear()
        if self._active:
            self._service.cancel()
            self._active.clear()
        self._failed = True
        self._set_busy(False)
        self._emit_blocks()
        self._emit_error(f"{message}：{hint}" if hint else message)
        self._emit_status("翻译失败 · 点击「重试」", "error")

    def _on_service_cancelled(self, rid: int) -> None:
        index = self._active.pop(rid, None)
        if index is None:
            return
        self._drafts.pop(rid, None)
        if index is not None and 0 <= index < len(self._blocks):
            block = self._blocks[index]
            if block.status == "translating":
                block.status = "pending"
                block.translation = ""
                self._emit_blocks()
        if self._active:
            self._pump_translation_queue()
        else:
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
