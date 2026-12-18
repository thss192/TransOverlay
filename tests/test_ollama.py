from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from transoverlay.providers.base import (
    ModelInfo,
    TranslationCancelled,
    TranslationError,
)
from transoverlay.providers.ollama import OllamaProvider, choose_auto_model


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_json(self, status: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append({"method": "GET", "path": self.path})
        if self.path == "/api/tags":
            self._send_json(200, {"models": self.server.tags_models})
        else:
            self._send_json(404, {"error": "404 page not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = {}
        self.server.requests.append({"method": "POST", "path": self.path, "body": body})
        if self.path != "/api/chat":
            self._send_json(404, {"error": "404 page not found"})
            return
        scenario = self.server.scenario
        if scenario == "not_found":
            self._send_json(
                404,
                {"error": f"model '{body.get('model')}' not found, try pulling it first"},
            )
            return
        if scenario == "memory":
            self._send_json(
                500,
                {"error": "model requires more system memory (6.0 GiB) than is available (4.0 GiB)"},
            )
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.end_headers()
        if scenario == "bad_json":
            self.wfile.write(b"this is not json\n")
            self.wfile.flush()
            return
        if scenario == "empty":
            lines = [{"message": {"role": "assistant", "content": ""}, "done": True}]
        elif scenario == "length":
            lines = [
                {"message": {"role": "assistant", "content": "你好"}, "done": False},
                {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "length"},
            ]
        elif scenario == "stream_error":
            lines = [
                {"message": {"role": "assistant", "content": "半"}, "done": False},
                {"error": "model runner has unexpectedly stopped"},
            ]
        else:
            lines = [
                {"message": {"role": "assistant", "content": piece}, "done": False}
                for piece in self.server.chunks
            ]
            lines.append(
                {
                    "message": {"role": "assistant", "content": ""},
                    "done": True,
                    "done_reason": "stop",
                }
            )
        try:
            for line in lines:
                if self.server.chunk_delay:
                    time.sleep(self.server.chunk_delay)
                self.wfile.write((json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


TAG_MODELS = [
    {
        "name": "qwen2.5:0.5b",
        "size": 397_807_936,
        "details": {"parameter_size": "0.5B", "quantization_level": "Q4_K_M", "family": "qwen2"},
    },
    {
        "name": "llama3.2:latest",
        "size": 2_019_377_376,
        "details": {"parameter_size": "3.2B", "quantization_level": "Q4_K_M", "family": "llama"},
    },
    {
        "name": "deepseek-r1:7b",
        "size": 4_683_073_184,
        "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M", "family": "qwen2"},
    },
]


@pytest.fixture
def ollama_server():
    server = _Server(("127.0.0.1", 0), _Handler)
    server.base_url = f"http://127.0.0.1:{server.server_address[1]}"  # type: ignore[attr-defined]
    server.scenario = "stream"  # type: ignore[attr-defined]
    server.chunks = ["你好，", "世界！"]  # type: ignore[attr-defined]
    server.chunk_delay = 0.0  # type: ignore[attr-defined]
    server.tags_models = TAG_MODELS  # type: ignore[attr-defined]
    server.requests = []  # type: ignore[attr-defined]
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _provider(server, model: str = "", **kwargs) -> OllamaProvider:
    return OllamaProvider(
        server.base_url,
        requested_model=model,
        chat_timeout=kwargs.pop("chat_timeout", 2.0),
        list_timeout=kwargs.pop("list_timeout", 1.0),
        **kwargs,
    )


def test_list_models_parses_tags(ollama_server):
    models = _provider(ollama_server).list_models()
    assert [m.name for m in models] == ["qwen2.5:0.5b", "llama3.2:latest", "deepseek-r1:7b"]
    first = models[0]
    assert first.size_bytes == 397_807_936
    assert first.parameter_size == "0.5B"
    assert first.quantization == "Q4_K_M"
    assert first.size_text == "398 MB"
    assert first.summary == "398 MB · Q4_K_M"
    assert ollama_server.requests[0]["path"] == "/api/tags"


def test_choose_auto_model_prefers_installed_qwen(tmp_path):
    models = [
        ModelInfo("llama3.2:latest", parameter_size="3.2B"),
        ModelInfo("deepseek-r1:7b", parameter_size="7.6B"),
        ModelInfo("qwen2.5:0.5b", parameter_size="0.5B"),
    ]
    assert choose_auto_model(models).name == "qwen2.5:0.5b"


def test_choose_auto_model_prefers_capable_quality_models():
    models = [
        ModelInfo("qwen2.5:0.5b", parameter_size="0.5B"),
        ModelInfo("qwen2.5:7b", parameter_size="7.6B"),
        ModelInfo("llama3.2:3b", parameter_size="3.2B"),
    ]
    assert choose_auto_model(models).name == "qwen2.5:7b"
    models.append(ModelInfo("translategemma:4b", parameter_size="4B"))
    assert choose_auto_model(models).name == "translategemma:4b"


def test_choose_auto_model_handles_empty_list():
    with pytest.raises(TranslationError) as info:
        choose_auto_model([])
    assert "没有可用的本地模型" in info.value.message
    assert "ollama pull" in info.value.hint


def test_resolve_model_explicit_does_not_call_server(ollama_server):
    provider = _provider(ollama_server, model="my-custom:latest")
    assert provider.resolve_model() == "my-custom:latest"
    assert ollama_server.requests == []


def test_resolve_model_auto_uses_tags(ollama_server):
    provider = _provider(ollama_server)
    assert provider.resolve_model() == "qwen2.5:0.5b"
    assert ollama_server.requests[-1]["path"] == "/api/tags"


def test_chat_stream_parses_ndjson_and_builds_request(ollama_server):
    provider = _provider(ollama_server)
    messages = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hello"}]
    cancel = threading.Event()
    chunks = list(provider.chat_stream("qwen2.5:0.5b", messages, cancel))
    assert chunks == ["你好，", "世界！"]
    request = ollama_server.requests[-1]
    assert request["path"] == "/api/chat"
    body = request["body"]
    assert body["model"] == "qwen2.5:0.5b"
    assert body["stream"] is True
    assert body["messages"] == messages
    assert body["options"]["temperature"] == 0.2
    assert body["options"]["num_ctx"] == 4096
    assert body["keep_alive"] == "10m"
    assert "think" not in body


def test_chat_stream_disables_thinking_for_reasoning_models(ollama_server):
    provider = _provider(ollama_server)
    messages = [{"role": "user", "content": "hello"}]
    list(provider.chat_stream("qwen3:8b", messages, threading.Event()))
    assert ollama_server.requests[-1]["body"]["think"] is False
    list(provider.chat_stream("deepseek-r1:7b", messages, threading.Event()))
    assert ollama_server.requests[-1]["body"]["think"] is False


def test_missing_model_error_includes_pull_hint(ollama_server):
    ollama_server.scenario = "not_found"
    provider = _provider(ollama_server)
    with pytest.raises(TranslationError) as info:
        list(provider.chat_stream("missing:7b", [{"role": "user", "content": "hi"}], threading.Event()))
    assert "未找到模型" in info.value.message
    assert "missing:7b" in info.value.message
    assert "ollama pull missing:7b" in info.value.hint


def test_memory_error_is_actionable(ollama_server):
    ollama_server.scenario = "memory"
    provider = _provider(ollama_server)
    with pytest.raises(TranslationError) as info:
        list(provider.chat_stream("qwen2.5:7b", [{"role": "user", "content": "hi"}], threading.Event()))
    assert "显存或内存不足" in info.value.message
    assert "更小的模型" in info.value.hint


def test_malformed_stream_data_raises_friendly_error(ollama_server):
    ollama_server.scenario = "bad_json"
    provider = _provider(ollama_server)
    with pytest.raises(TranslationError) as info:
        list(provider.chat_stream("qwen2.5:0.5b", [], threading.Event()))
    assert "无法解析" in info.value.message


def test_truncated_output_raises_after_partial_chunks(ollama_server):
    ollama_server.scenario = "length"
    provider = _provider(ollama_server)
    generator = provider.chat_stream("qwen2.5:0.5b", [], threading.Event())
    assert next(generator) == "你好"
    with pytest.raises(TranslationError) as info:
        next(generator)
    assert "截断" in info.value.message


def test_in_stream_error_object_raises(ollama_server):
    ollama_server.scenario = "stream_error"
    provider = _provider(ollama_server)
    generator = provider.chat_stream("qwen2.5:0.5b", [], threading.Event())
    assert next(generator) == "半"
    with pytest.raises(TranslationError) as info:
        next(generator)
    assert "Ollama 无法完成翻译" in info.value.message


def test_cancel_stops_iteration_immediately(ollama_server):
    ollama_server.chunks = ["one", "two", "three"]
    ollama_server.chunk_delay = 0.02
    provider = _provider(ollama_server)
    cancel = threading.Event()
    generator = provider.chat_stream("qwen2.5:0.5b", [], cancel)
    assert next(generator) == "one"
    cancel.set()
    with pytest.raises(TranslationCancelled):
        next(generator)


def test_cancel_before_request_does_not_touch_server(ollama_server):
    provider = _provider(ollama_server)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TranslationCancelled):
        list(provider.chat_stream("qwen2.5:0.5b", [], cancel))
    assert ollama_server.requests == []


def test_read_timeout_is_friendly(ollama_server):
    ollama_server.chunk_delay = 0.35
    provider = _provider(ollama_server, chat_timeout=0.12)
    start = time.monotonic()
    with pytest.raises(TranslationError) as info:
        list(provider.chat_stream("qwen2.5:0.5b", [], threading.Event()))
    assert "超时" in info.value.message
    assert time.monotonic() - start < 2.0


def test_connection_refused_is_friendly():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    provider = OllamaProvider(f"http://127.0.0.1:{port}", chat_timeout=0.5, list_timeout=0.5)
    with pytest.raises(TranslationError) as info:
        provider.list_models()
    assert "无法连接到本地 Ollama 服务" in info.value.message
    assert "Ollama" in info.value.hint


def test_invalid_base_url_is_rejected_before_network():
    provider = OllamaProvider("not-a-url")
    with pytest.raises(TranslationError) as info:
        provider.list_models()
    assert "服务地址无效" in info.value.message
    with pytest.raises(TranslationError):
        list(provider.chat_stream("m", [], threading.Event()))


def test_base_url_with_api_suffix_is_normalised(ollama_server):
    provider = OllamaProvider(ollama_server.base_url + "/api/")
    provider.list_models()
    assert ollama_server.requests[-1]["path"] == "/api/tags"


def test_wrong_endpoint_404_is_explained(ollama_server):
    provider = OllamaProvider(ollama_server.base_url + "/proxy")
    with pytest.raises(TranslationError) as info:
        provider.list_models()
    assert "地址" in info.value.message
