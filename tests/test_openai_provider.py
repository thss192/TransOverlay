from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from transoverlay.providers.base import TranslationError
from transoverlay.providers.openai_compat import (
    OpenAICompatibleProvider,
    normalize_remote_base_url,
)


def test_normalize_remote_base_url():
    assert normalize_remote_base_url("https://x.test/v1/") == "https://x.test/v1"
    assert normalize_remote_base_url("https://x.test/v1/chat/completions") == "https://x.test/v1"
    for bad in ("", "x.test/v1", "ftp://x.test", "https://x.test?key=1"):
        with pytest.raises(ValueError):
            normalize_remote_base_url(bad)


def test_remote_provider_requires_key():
    provider = OpenAICompatibleProvider("http://127.0.0.1:9/v1", "", "deepseek-chat")
    with pytest.raises(TranslationError) as caught:
        provider.list_models()
    assert caught.value.code == "remote_key_missing"


class _Handler(BaseHTTPRequestHandler):
    require_auth = "Bearer sk-good"

    def log_message(self, *args):  # keep pytest output quiet
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != self.require_auth:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"invalid key"}}')
            return
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "deepseek-chat"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.headers.get("Authorization") != self.require_auth:
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"invalid key"}}')
            return
        assert self.path == "/v1/chat/completions"
        assert payload["stream"] is True
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for piece in ("你好", "，世界"):
            chunk = {"choices": [{"delta": {"content": piece}}]}
            self.wfile.write(("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def remote_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()


def test_remote_provider_lists_models_and_streams(remote_server):
    provider = OpenAICompatibleProvider(remote_server, "sk-good", "deepseek-chat")
    assert [model.name for model in provider.list_models()] == ["deepseek-chat"]
    chunks = list(provider.chat_stream("deepseek-chat", [{"role": "user", "content": "hi"}], threading.Event()))
    assert "".join(chunks) == "你好，世界"


def test_remote_provider_maps_auth_error_without_leaking_key(remote_server):
    provider = OpenAICompatibleProvider(remote_server, "sk-bad", "deepseek-chat")
    with pytest.raises(TranslationError) as caught:
        provider.list_models()
    assert caught.value.code == "remote_auth"
    assert "sk-bad" not in str(caught.value)
