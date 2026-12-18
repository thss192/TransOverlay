from __future__ import annotations

from PySide6.QtCore import QObject

from tests.helpers import FakeProvider, wait_until
from transoverlay.providers.base import TranslationError
from transoverlay.workers import TranslationService


class Recorder(QObject):
    def __init__(self, service: TranslationService) -> None:
        super().__init__()
        self.events: list[tuple] = []
        service.meta.connect(self._on_meta)
        service.delta.connect(self._on_delta)
        service.succeeded.connect(self._on_succeeded)
        service.failed.connect(self._on_failed)
        service.cancelled.connect(self._on_cancelled)

    def _on_meta(self, rid, model, target):
        self.events.append(("meta", rid, model, target))

    def _on_delta(self, rid, text):
        self.events.append(("delta", rid, text))

    def _on_succeeded(self, rid, elapsed):
        self.events.append(("succeeded", rid, elapsed))

    def _on_failed(self, rid, message, hint):
        self.events.append(("failed", rid, message, hint))

    def _on_cancelled(self, rid):
        self.events.append(("cancelled", rid))

    def of(self, rid: int, kind: str | None = None) -> list[tuple]:
        return [e for e in self.events if e[1] == rid and (kind is None or e[0] == kind)]

    def terminal(self, rid: int) -> tuple | None:
        for event in self.events:
            if event[1] == rid and event[0] in ("succeeded", "failed", "cancelled"):
                return event
        return None

    def text(self, rid: int) -> str:
        return "".join(e[2] for e in self.of(rid, "delta"))


def test_service_emits_meta_deltas_and_success(qapp):
    provider = FakeProvider(["Hel", "lo"])
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid)[0] == "succeeded"
    assert recorder.of(rid, "meta") == [("meta", rid, "fake-model", "zh-CN")]
    assert recorder.text(rid) == "Hello"
    assert recorder.of(rid, "failed") == []
    assert recorder.terminal(rid)[2] >= 0
    call = provider.calls[0]
    assert call["model"] == "fake-model"
    assert call["messages"][1]["content"] == "Hello"
    assert "Simplified Chinese" in call["messages"][0]["content"]


def test_service_filters_reasoning_blocks(qapp):
    provider = FakeProvider(["<think>hidden reasoning</think>", "你好，", "世界"])
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid)[0] == "succeeded"
    assert recorder.text(rid) == "你好，世界"
    assert "hidden" not in recorder.text(rid)


def test_service_maps_translation_error(qapp):
    provider = FakeProvider(error=TranslationError("服务不可用", "请启动 Ollama。"))
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid) == ("failed", rid, "服务不可用", "请启动 Ollama。")
    assert recorder.of(rid, "succeeded") == []


def test_service_maps_unexpected_exception(qapp):
    provider = FakeProvider(error=RuntimeError("boom"))
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid)[0] == "failed"
    assert "意外错误" in recorder.terminal(rid)[2]
    assert "日志" in recorder.terminal(rid)[3]


def test_service_treats_whitespace_only_output_as_empty(qapp):
    provider = FakeProvider(["   ", "\n\t"])
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid)[0] == "failed"
    assert "没有返回译文" in recorder.terminal(rid)[2]


def test_new_request_cancels_the_old_one(qapp):
    provider = FakeProvider(["a", "b", "c", "d", "e"], delay=0.05)
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid1 = service.translate("Hello", "auto")
    assert provider.started.wait(1.0)
    provider.pieces = ["NEW"]
    provider.delay = 0.0
    rid2 = service.translate("Hi", "auto")
    assert rid2 == rid1 + 1
    assert wait_until(qapp, lambda: recorder.terminal(rid2) is not None)
    assert wait_until(qapp, lambda: recorder.terminal(rid1) is not None)
    assert recorder.terminal(rid2)[0] == "succeeded"
    assert recorder.terminal(rid1)[0] == "cancelled"
    assert recorder.text(rid2) == "NEW"
    assert recorder.of(rid1, "succeeded") == []
    assert recorder.of(rid1, "failed") == []


def test_explicit_cancel_emits_cancelled(qapp):
    provider = FakeProvider(["a", "b", "c"], delay=0.05)
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert provider.started.wait(1.0)
    service.cancel()
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid) == ("cancelled", rid)


def test_replace_active_false_allows_overlapping_requests(qapp):
    provider = FakeProvider(["a", "b"], delay=0.12)
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid1 = service.translate("First block", "auto", replace_active=False)
    rid2 = service.translate("Second block", "auto", replace_active=False)
    rid3 = service.translate("Third block", "auto", replace_active=False)
    assert len({rid1, rid2, rid3}) == 3
    assert wait_until(
        qapp,
        lambda: all(recorder.terminal(rid) is not None for rid in (rid1, rid2, rid3)),
        3.0,
    )
    assert all(recorder.terminal(rid)[0] == "succeeded" for rid in (rid1, rid2, rid3))
    assert all(recorder.text(rid) == "ab" for rid in (rid1, rid2, rid3))
    assert len(provider.calls) == 3


def test_runaway_model_output_is_stopped_and_reported(qapp):
    provider = FakeProvider(["1234", "5678", "9012"])
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Contents", "auto", max_output_chars=6)
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None, 3.0)
    assert recorder.terminal(rid)[0] == "failed"
    assert "模型输出失控" in recorder.terminal(rid)[2]
    assert len(recorder.text(rid)) <= 6


def test_set_provider_cancels_current_request(qapp):
    provider = FakeProvider(["a", "b", "c"], delay=0.05)
    service = TranslationService(provider)
    recorder = Recorder(service)
    rid = service.translate("Hello", "auto")
    assert provider.started.wait(1.0)
    replacement = FakeProvider(["replacement"])
    service.set_provider(replacement)
    assert wait_until(qapp, lambda: recorder.terminal(rid) is not None)
    assert recorder.terminal(rid)[0] == "cancelled"
    rid2 = service.translate("Hi", "auto")
    assert wait_until(qapp, lambda: recorder.terminal(rid2) is not None)
    assert recorder.terminal(rid2)[0] == "succeeded"
    assert recorder.text(rid2) == "replacement"
    assert len(replacement.calls) == 1
