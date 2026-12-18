from __future__ import annotations

import threading

import pytest

from transoverlay.providers.base import TranslationCancelled, TranslationError
from transoverlay.providers.ollama import OllamaProvider


class _Response:
    def __init__(self, lines):
        self._lines = list(lines)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def close(self):
        pass

    def __iter__(self):
        return iter(self._lines)


def test_pull_model_streams_progress(monkeypatch):
    provider = OllamaProvider("http://127.0.0.1:11434")
    lines = [
        b'{"status":"pulling manifest"}\n',
        b'{"status":"pulling abc","total":100,"completed":50}\n',
        b'{"status":"success"}\n',
    ]
    seen_requests = []

    def fake_open(request, timeout):
        seen_requests.append(request)
        return _Response(lines)

    monkeypatch.setattr(provider, "_open", fake_open)
    progress = []
    provider.pull_model("qwen2.5:0.5b", progress=progress.append)
    assert [item["status"] for item in progress] == ["pulling manifest", "pulling abc", "success"]
    assert seen_requests[0].full_url == "http://127.0.0.1:11434/api/pull"


def test_pull_model_reports_server_error(monkeypatch):
    provider = OllamaProvider("http://127.0.0.1:11434")
    monkeypatch.setattr(
        provider, "_open", lambda request, timeout: _Response([b'{"error":"pull failed"}\n'])
    )
    with pytest.raises(TranslationError) as caught:
        provider.pull_model("missing-model")
    assert caught.value.code == "model_pull_failed"


def test_pull_model_can_be_cancelled(monkeypatch):
    provider = OllamaProvider("http://127.0.0.1:11434")
    monkeypatch.setattr(
        provider, "_open", lambda request, timeout: _Response([b'{"status":"pulling"}\n'])
    )
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TranslationCancelled):
        provider.pull_model("qwen2.5:0.5b", cancel=cancel)
