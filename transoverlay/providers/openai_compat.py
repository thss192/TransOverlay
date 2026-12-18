"""OpenAI-compatible streaming provider for user-supplied remote APIs.

The API key is provided by the caller (loaded from Windows DPAPI storage);
this module never logs or includes it in an error message.  Both the model
list and ``/chat/completions`` use the standard OpenAI wire format.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import closing
from urllib.parse import urlsplit

from .base import ModelInfo, TranslationCancelled, TranslationError, TranslationProvider

logger = logging.getLogger(__name__)

DEFAULT_REMOTE_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_REMOTE_MODEL = "deepseek-chat"
REMOTE_PRESETS: dict[str, tuple[str, str, str]] = {
    "deepseek": ("DeepSeek", DEFAULT_REMOTE_BASE_URL, DEFAULT_REMOTE_MODEL),
    "openai": ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini"),
    "custom": ("自定义（OpenAI 兼容）", "", ""),
}


def normalize_remote_base_url(value: str) -> str:
    """Return a clean OpenAI-compatible API root, or raise ValueError."""
    if not isinstance(value, str):
        raise TypeError("服务地址必须是文本")
    text = value.strip().rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if text.lower().endswith(suffix):
            text = text[: -len(suffix)].rstrip("/")
    try:
        parts = urlsplit(text)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname)
        _ = parts.port
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("服务地址应以 https:// 或 http:// 开头，例如 https://api.deepseek.com/v1")
    if parts.query or parts.fragment:
        raise ValueError("服务地址中不要包含 ? 查询参数或 # 片段。")
    return text


def _detail_from_body(raw: bytes, limit: int = 240) -> str:
    text = raw.decode("utf-8", "replace")
    detail = ""
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            err = obj.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "")
            elif err:
                detail = str(err)
            if not detail:
                detail = str(obj.get("message") or "")
    except ValueError:
        detail = text.strip()
    return detail.strip().replace("\n", " ")[:limit]


class OpenAICompatibleProvider(TranslationProvider):
    def __init__(
        self,
        base_url: str = DEFAULT_REMOTE_BASE_URL,
        api_key: str = "",
        requested_model: str = DEFAULT_REMOTE_MODEL,
        chat_timeout: float = 180.0,
        list_timeout: float = 12.0,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = (api_key or "").strip()
        self.requested_model = (requested_model or "").strip()
        self.chat_timeout = chat_timeout
        self.list_timeout = list_timeout

    def _url(self, endpoint: str) -> str:
        return f"{self.base_url}{endpoint}"

    def _headers(self, json_body: bool = False) -> dict[str, str]:
        headers = {"Accept": "application/json", "Authorization": f"Bearer {self.api_key}"}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _open(self, request: urllib.request.Request, timeout: float):
        host = (urlsplit(request.full_url).hostname or "").lower()
        if host in {"127.0.0.1", "localhost", "::1"}:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        else:
            opener = urllib.request.build_opener()
        return opener.open(request, timeout=timeout)

    def _check_config(self) -> None:
        try:
            normalize_remote_base_url(self.base_url)
        except ValueError as exc:
            raise TranslationError("远程 API 地址无效", str(exc), code="remote_config") from exc
        if not self.api_key:
            raise TranslationError(
                "尚未填写远程 API 密钥",
                "请在模型设置向导中选择「远程 API」并填写密钥，再测试连接。",
                code="remote_key_missing",
            )

    def _transport_error(self, exc: BaseException) -> TranslationError:
        reason: object = exc
        if isinstance(exc, urllib.error.URLError):
            reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return TranslationError(
                "远程 API 响应超时",
                "请检查网络连接、服务地址和模型名称，然后重试。",
                code="remote_network",
            )
        if isinstance(reason, socket.gaierror):
            return TranslationError(
                "无法解析远程 API 地址",
                "请检查设置中的 API Base URL，例如 https://api.deepseek.com/v1。",
                code="remote_network",
            )
        if isinstance(reason, ConnectionRefusedError) or getattr(reason, "winerror", None) == 10061:
            return TranslationError(
                "无法连接到远程 API",
                "请检查网络连接和服务地址，然后重试。",
                code="remote_network",
            )
        logger.warning("Remote API transport error: %r", exc)
        return TranslationError(
            "无法与远程 API 通信",
            "请检查网络连接和服务地址，然后重试。",
            code="remote_network",
        )

    def _http_error(self, exc: urllib.error.HTTPError) -> TranslationError:
        try:
            detail = _detail_from_body(exc.read())
        except OSError:
            detail = ""
        if exc.code in (401, 403):
            return TranslationError(
                "远程 API 密钥无效或没有权限",
                "请检查 API Key 是否填写正确、是否已开通所选模型；也可以重新测试连接。",
                code="remote_auth",
            )
        if exc.code == 404:
            return TranslationError(
                "远程 API 地址或模型不存在",
                "请检查 Base URL（通常以 /v1 结尾）和模型名称是否正确。"
                + (f" 服务返回：{detail}" if detail else ""),
                code="remote_config",
            )
        if exc.code == 429:
            return TranslationError(
                "远程 API 请求过于频繁或余额不足",
                "请稍后重试，或检查服务商的配额和账户余额。",
                code="remote_limit",
            )
        if exc.code >= 500:
            return TranslationError(
                f"远程 API 服务暂时不可用（HTTP {exc.code}）",
                "请稍后重试。" + (f" 服务返回：{detail}" if detail else ""),
                code="remote_server",
            )
        return TranslationError(
            f"远程 API 请求失败（HTTP {exc.code}）",
            detail or "请检查模型名称、账户权限和服务商状态。",
            code="remote_error",
        )

    def list_models(self) -> list[ModelInfo]:
        self._check_config()
        request = urllib.request.Request(self._url("/models"), headers=self._headers(), method="GET")
        try:
            with self._open(request, timeout=self.list_timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from exc
        except urllib.error.URLError as exc:
            raise self._transport_error(exc) from exc
        except (TimeoutError, OSError) as exc:
            raise self._transport_error(exc) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
            items = payload.get("data", []) if isinstance(payload, dict) else []
            if not isinstance(items, list):
                raise TypeError("data is not a list")
        except (TypeError, ValueError, UnicodeDecodeError) as exc:
            raise TranslationError(
                "远程 API 返回了无法识别的模型列表",
                "请确认 Base URL 指向 OpenAI 兼容接口的根地址（通常以 /v1 结尾）。",
                code="remote_config",
            ) from exc
        models: list[ModelInfo] = []
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and item["id"].strip():
                models.append(ModelInfo(name=item["id"].strip()))
        return models

    def resolve_model(self) -> str:
        if not self.requested_model:
            raise TranslationError(
                "尚未填写远程模型名称",
                "请在模型设置向导中选择预设，或填写服务商提供的模型名称。",
                code="remote_config",
            )
        return self.requested_model

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        cancel: threading.Event,
    ) -> Iterator[str]:
        self._check_config()
        if cancel.is_set():
            raise TranslationCancelled()
        payload = {
            "model": model,
            "messages": messages,
            "stream": True,
            "temperature": 0.2,
        }
        request = urllib.request.Request(
            self._url("/chat/completions"),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={**self._headers(json_body=True), "Accept": "text/event-stream"},
            method="POST",
        )
        try:
            response = self._open(request, timeout=self.chat_timeout)
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from exc
        except urllib.error.URLError as exc:
            raise self._transport_error(exc) from exc
        except (TimeoutError, OSError) as exc:
            raise self._transport_error(exc) from exc
        with closing(response):
            try:
                for raw_line in response:
                    if cancel.is_set():
                        raise TranslationCancelled()
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line or line.startswith((":", "event:")):
                        continue
                    data = line[5:].strip() if line.startswith("data:") else line
                    if data == "[DONE]":
                        break
                    if not data:
                        continue
                    try:
                        obj = json.loads(data)
                    except ValueError as exc:
                        raise TranslationError(
                            "远程 API 返回了无法解析的流式数据",
                            "请确认服务地址支持 OpenAI 兼容的流式 Chat Completions。",
                            code="remote_protocol",
                        ) from exc
                    if isinstance(obj, dict) and obj.get("error"):
                        err = obj["error"]
                        detail = err.get("message") if isinstance(err, dict) else str(err)
                        raise TranslationError(
                            "远程 API 返回错误",
                            str(detail or "请检查 API 密钥、模型名称和服务地址。")[:300],
                            code="remote_error",
                        )
                    choices = obj.get("choices") if isinstance(obj, dict) else None
                    if isinstance(choices, list) and choices:
                        delta = choices[0].get("delta") or choices[0].get("message") or {}
                        content = delta.get("content") if isinstance(delta, dict) else None
                        if content:
                            yield str(content)
                            if not line.startswith("data:"):
                                break
            except UnicodeDecodeError as exc:
                raise TranslationError(
                    "远程 API 返回了无法解码的数据",
                    "请确认服务地址支持 OpenAI 兼容的流式接口。",
                    code="remote_protocol",
                ) from exc
