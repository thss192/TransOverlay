"""Background translation service: provider streaming on a daemon thread."""

from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QObject, Signal

from .languages import build_messages
from .providers.base import TranslationCancelled, TranslationError, TranslationProvider
from .textproc import strip_reasoning_stream

logger = logging.getLogger(__name__)


class TranslationService(QObject):
    """Runs translation requests and emits progress on the GUI thread.

    Every request has a monotonically increasing id.  Consumers ignore events
    for old ids, which makes rapid retries and target-language changes safe.
    """

    meta = Signal(int, str, str)  # request id, model name, resolved target code
    delta = Signal(int, str)
    succeeded = Signal(int, float)  # request id, elapsed seconds
    failed = Signal(int, str, str)  # request id, message, hint
    cancelled = Signal(int)

    def __init__(self, provider: TranslationProvider, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._provider = provider
        self._lock = threading.Lock()
        self._cancels: dict[int, threading.Event] = {}
        self._request_id = 0

    def set_provider(self, provider: TranslationProvider) -> None:
        old_cancels: list[threading.Event]
        with self._lock:
            self._provider = provider
            old_cancels = list(self._cancels.values())
            self._cancels.clear()
        for cancel in old_cancels:
            cancel.set()

    @property
    def provider(self) -> TranslationProvider:
        with self._lock:
            return self._provider

    def cancel(self) -> None:
        with self._lock:
            cancels = list(self._cancels.values())
            self._cancels.clear()
        for cancel in cancels:
            cancel.set()

    def translate(
        self,
        text: str,
        target_code: str,
        *,
        replace_active: bool = True,
        max_output_chars: int | None = None,
    ) -> int:
        """Start a translation request and return its id.

        ``replace_active`` keeps the historical single-request behaviour: a
        new request cancels older ones.  The overlay passes ``False`` to run
        several independent blocks concurrently (Ollama can batch them), which
        removes the per-block wait between requests.
        """
        with self._lock:
            if replace_active:
                for old in self._cancels.values():
                    old.set()
                self._cancels.clear()
            self._request_id += 1
            request_id = self._request_id
            cancel = threading.Event()
            self._cancels[request_id] = cancel
            provider = self._provider
        thread = threading.Thread(
            target=self._run,
            args=(request_id, provider, text, target_code, cancel, max_output_chars),
            name=f"TransOverlayTranslate-{request_id}",
            daemon=True,
        )
        thread.start()
        return request_id

    def _clear_cancel(self, request_id: int) -> None:
        with self._lock:
            self._cancels.pop(request_id, None)

    def _run(
        self,
        request_id: int,
        provider: TranslationProvider,
        text: str,
        target_code: str,
        cancel: threading.Event,
        max_output_chars: int | None,
    ) -> None:
        started = time.perf_counter()
        try:
            if cancel.is_set():
                raise TranslationCancelled()
            messages, resolved_target = build_messages(text, target_code)
            model = provider.resolve_model()
            if cancel.is_set():
                raise TranslationCancelled()
            self.meta.emit(request_id, model, resolved_target)
            logger.info(
                "Translation request %s started (model=%s, target=%s)",
                request_id,
                model,
                resolved_target,
            )
            produced = False
            produced_chars = 0
            raw_chunks = provider.chat_stream(model, messages, cancel)
            for piece in strip_reasoning_stream(raw_chunks):
                if cancel.is_set():
                    raise TranslationCancelled()
                produced_chars += len(piece)
                if max_output_chars is not None and produced_chars > max_output_chars:
                    cancel.set()
                    raise TranslationError(
                        "模型输出失控",
                        "模型输出的长度远超原文，已自动停止这次翻译。请重试，或换用更稳定的非推理模型。",
                    )
                self.delta.emit(request_id, piece)
                if piece.strip():
                    produced = True
            if cancel.is_set():
                raise TranslationCancelled()
            if not produced:
                raise TranslationError(
                    "模型没有返回译文",
                    "请重试；若问题持续，请在设置中换用其他非推理模型。",
                )
            elapsed = time.perf_counter() - started
            logger.info(
                "Translation request %s finished in %.2fs",
                request_id,
                elapsed,
            )
            self.succeeded.emit(request_id, elapsed)
        except TranslationCancelled:
            logger.info("Translation request %s cancelled", request_id)
            self.cancelled.emit(request_id)
        except TranslationError as exc:
            logger.warning(
                "Translation request %s failed: %s %s", request_id, exc.message, exc.hint
            )
            self.failed.emit(request_id, exc.message, exc.hint)
        except Exception:
            logger.exception("Unexpected translation failure (request %s)", request_id)
            self.failed.emit(
                request_id,
                "翻译时发生了意外错误",
                "请重试；如果问题持续出现，请查看日志文件。",
            )
        finally:
            self._clear_cancel(request_id)
