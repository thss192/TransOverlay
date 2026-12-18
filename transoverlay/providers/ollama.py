"""Streaming client for the Ollama local HTTP API.

Only the Python standard library is used here.  The client deliberately talks
to ``/api/chat`` (NDJSON streaming) and never sends data anywhere except the
user-configured base URL.
"""

from __future__ import annotations

import http.client
import json
import logging
import re
import socket
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from contextlib import closing
from urllib.parse import urlsplit

from .base import ModelInfo, TranslationCancelled, TranslationError, TranslationProvider

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://127.0.0.1:11434"
CHAT_TIMEOUT = 180.0
LIST_TIMEOUT = 4.0
CHAT_OPTIONS = {"temperature": 0.2, "top_p": 0.9, "num_ctx": 4096}
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_THINKING_MARKERS = ("deepseek-r1", "qwen3", "qwq", "gpt-oss", "magistral")


def _families_and_size(model: ModelInfo) -> tuple[str, float | None]:
    name = model.name.lower().strip()
    base = name.rsplit("/", 1)[-1].split(":", 1)[0]
    size: float | None = None
    match = re.search(r"(\d+(?:\.\d+)?)\s*([bm])", model.parameter_size.strip().lower())
    if match:
        value = float(match.group(1))
        size = value / 1000 if match.group(2) == "m" else value
    if size is None:
        tag = name.rsplit(":", 1)[-1] if ":" in name else name
        match = re.search(r"(\d+(?:\.\d+)?)\s*b", tag)
        if match:
            size = float(match.group(1))
    return base, size


def _auto_model_score(model: ModelInfo) -> float:
    base, size = _families_and_size(model)
    if "translategemma" in base:
        family_score = 110.0
    elif base.startswith("qwen2.5"):
        family_score = 86.0
    elif base.startswith("qwen3"):
        family_score = 84.0
    elif base.startswith("gemma3"):
        family_score = 78.0
    elif base.startswith("gemma2"):
        family_score = 68.0
    elif base.startswith(("llama3.2", "llama3.1")):
        family_score = 58.0
    elif base.startswith("qwen2"):
        family_score = 50.0
    elif "deepseek" in base:
        # Reasoning models are slow at overlay latency and may emit <think>.
        family_score = 20.0
    else:
        family_score = 45.0

    if size is None:
        size_score = 5.0
    elif size < 1.5:
        size_score = 2.0
    elif size < 3.0:
        size_score = 9.0
    elif size < 6.0:
        size_score = 16.0
    elif size <= 10.0:
        size_score = 20.0 - abs(size - 7.5) * 0.6
    elif size <= 15.0:
        size_score = 16.0
    elif size <= 20.0:
        size_score = 8.0
    else:
        size_score = -15.0
    return family_score + size_score


def choose_auto_model(models: list[ModelInfo]) -> ModelInfo:
    """Pick the best installed model for an 8 GB-class GPU, heuristically."""
    if not models:
        raise TranslationError(
            "没有可用的本地模型",
            "请先在终端运行：ollama pull qwen2.5:7b，下载完成后再试。",
            code="no_models",
        )
    return max(models, key=lambda m: (_auto_model_score(m), m.name))


def _supports_thinking(model: str) -> bool:
    lowered = model.lower()
    return any(marker in lowered for marker in _THINKING_MARKERS)


class OllamaProvider(TranslationProvider):
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        requested_model: str = "",
        chat_timeout: float = CHAT_TIMEOUT,
        list_timeout: float = LIST_TIMEOUT,
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        if self.base_url.endswith("/api"):
            self.base_url = self.base_url[:-4].rstrip("/")
        self.requested_model = requested_model.strip()
        self.chat_timeout = chat_timeout
        self.list_timeout = list_timeout

    # ------------------------------------------------------------------ helpers
    def _url(self, endpoint: str) -> str:
        return f"{self.base_url}{endpoint}"

    def _open(self, request: urllib.request.Request, timeout: float):
        try:
            host = urlsplit(request.full_url).hostname or ""
        except ValueError:
            host = ""
        # Local endpoints must never be sent through a system/corporate proxy.
        if host in _LOCAL_HOSTS:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        else:
            opener = urllib.request.build_opener()
        return opener.open(request, timeout=timeout)

    def _validate_url(self) -> None:
        try:
            parts = urlsplit(self.base_url)
            valid = parts.scheme in ("http", "https") and bool(parts.hostname)
            _ = parts.port  # raises ValueError for a malformed port
        except ValueError:
            valid = False
        if not valid:
            raise TranslationError(
                "Ollama 服务地址无效",
                "请在设置中填写以 http:// 或 https:// 开头的完整地址，例如 http://127.0.0.1:11434。",
            )

    def _transport_error(self, exc: BaseException) -> TranslationError:
        reason: object = exc
        if isinstance(exc, urllib.error.URLError):
            reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return TranslationError(
                "Ollama 响应超时",
                "模型可能仍在加载，或原文过长。请稍后重试；若频繁超时，可在设置中换用更小的模型。",
            )
        if isinstance(reason, ConnectionRefusedError) or getattr(reason, "winerror", None) == 10061:
            return TranslationError(
                "无法连接到本地 Ollama 服务",
                "请确认 Ollama 正在运行（可从开始菜单打开 Ollama，或在终端执行 ollama serve），并检查设置中的服务地址。",
            )
        if isinstance(reason, socket.gaierror):
            return TranslationError(
                "无法解析 Ollama 服务地址",
                "请检查设置中的服务地址是否正确（默认：http://127.0.0.1:11434）。",
            )
        logger.warning("Ollama transport error: %r", exc)
        return TranslationError(
            "无法与 Ollama 服务通信",
            "请确认 Ollama 正在运行、服务地址填写正确，然后重试。",
        )

    @staticmethod
    def _connect_timeout_error() -> TranslationError:
        return TranslationError(
            "无法连接到本地 Ollama 服务",
            "连接超时：请确认 Ollama 正在运行（可从开始菜单打开 Ollama，或在终端执行 ollama serve），并检查设置中的服务地址。",
        )

    def _error_from_detail(self, detail: str, model: str | None = None) -> TranslationError:
        low = detail.lower()
        match = re.search(r"model\s+['\"]([^'\"]+)['\"]\s+not found", low)
        missing = match.group(1) if match else (model or self.requested_model or "")
        if "not found" in low or "pull" in low:
            title = f"未找到模型 {missing}" if missing else "未找到所选模型"
            return TranslationError(
                title,
                f"请先在终端运行：ollama pull {missing}；或在设置中点击「重新检测」并选择一个已安装的模型。"
                if missing
                else "请先在终端下载模型（例如 ollama pull qwen2.5:7b），或在设置中选择一个已安装的模型。",
            )
        if "memory" in low or "out of memory" in low or "vram" in low:
            return TranslationError(
                "模型加载失败：显存或内存不足",
                "请关闭占用显存的其他程序，或在设置中换用更小的模型（如 qwen2.5:3b / llama3.2:3b）。",
            )
        logger.warning("Ollama error detail: %s", detail)
        short = detail.strip().replace("\n", " ")[:240] or "未知错误"
        return TranslationError("Ollama 无法完成翻译", f"服务返回：{short}")

    def _http_error(self, exc: urllib.error.HTTPError, model: str | None = None) -> TranslationError:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace")
        except (OSError, http.client.HTTPException):  # pragma: no cover - defensive
            logger.debug("Could not read Ollama error response body", exc_info=True)
        detail = ""
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                detail = str(parsed.get("error") or parsed.get("message") or "")
        except (ValueError, TypeError):
            detail = raw.strip()
        if exc.code == 404:
            lower = detail.lower()
            looks_like_missing_model = (
                lower.startswith("model")
                or re.search(r"model\s+['\"][^'\"]+['\"]\s+not found", lower) is not None
            )
            if not looks_like_missing_model:
                # e.g. requesting /api/tags from a URL that is not an Ollama root.
                return TranslationError(
                    "Ollama 服务地址不正确（404）",
                    "请在设置中确认服务地址是 Ollama 的根地址，例如 http://127.0.0.1:11434。",
                )
            return self._error_from_detail(detail, model)
        if detail:
            return self._error_from_detail(detail, model)
        return TranslationError(
            f"Ollama 请求失败（HTTP {exc.code}）",
            "请确认 Ollama 版本与运行状态，然后重试。",
        )

    @staticmethod
    def _parse_model(raw: dict) -> ModelInfo | None:
        name = raw.get("name")
        if not isinstance(name, str) or not name:
            return None
        details = raw.get("details") if isinstance(raw.get("details"), dict) else {}
        size = raw.get("size")
        return ModelInfo(
            name=name,
            size_bytes=int(size) if isinstance(size, (int, float)) else 0,
            parameter_size=str(details.get("parameter_size") or ""),
            quantization=str(details.get("quantization_level") or ""),
        )

    # --------------------------------------------------------------- public API
    def list_models(self) -> list[ModelInfo]:
        self._validate_url()
        request = urllib.request.Request(
            self._url("/api/tags"),
            headers={"Accept": "application/json"},
            method="GET",
        )
        try:
            with self._open(request, timeout=self.list_timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise self._connect_timeout_error() from exc
            raise self._transport_error(exc) from exc
        except TimeoutError as exc:
            raise self._connect_timeout_error() from exc
        except OSError as exc:
            raise self._transport_error(exc) from exc
        try:
            payload = json.loads(raw.decode("utf-8"))
            items = payload.get("models", []) if isinstance(payload, dict) else []
            if not isinstance(items, list):
                raise TypeError("models is not a list")
        except (TypeError, ValueError, UnicodeDecodeError) as exc:
            raise TranslationError(
                "Ollama 返回了无法识别的数据",
                "请确认服务地址指向 Ollama，并尝试更新 Ollama 后重试。",
            ) from exc
        models = [m for m in (self._parse_model(x) for x in items if isinstance(x, dict)) if m]
        return models

    def resolve_model(self) -> str:
        if self.requested_model:
            return self.requested_model
        return choose_auto_model(self.list_models()).name

    def pull_model(
        self,
        model: str,
        cancel: threading.Event | None = None,
        progress=None,
    ) -> None:
        """Download a model through ``/api/pull``, streaming NDJSON progress."""
        self._validate_url()
        name = (model or "").strip()
        if not name:
            raise TranslationError("未选择要下载的模型", "请选择一个模型后再点击下载。", code="model_pull_failed")
        cancel = cancel or threading.Event()
        request = urllib.request.Request(
            self._url("/api/pull"),
            data=json.dumps({"name": name, "stream": True}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
            method="POST",
        )
        try:
            response = self._open(request, timeout=60.0)
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc, name) from exc
        except urllib.error.URLError as exc:
            raise self._transport_error(exc) from exc
        except (TimeoutError, OSError) as exc:
            raise self._transport_error(exc) from exc
        succeeded = False
        with closing(response):
            for raw_line in response:
                if cancel.is_set():
                    raise TranslationCancelled()
                line = raw_line.decode("utf-8", "replace").strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError as exc:
                    raise TranslationError(
                        "下载响应无法解析",
                        "请更新 Ollama 后重试。",
                        code="model_pull_failed",
                    ) from exc
                if not isinstance(obj, dict):
                    continue
                if obj.get("error"):
                    raise TranslationError(
                        f"模型下载失败：{name}",
                        str(obj["error"])[:300],
                        code="model_pull_failed",
                    )
                if callable(progress):
                    progress(obj)
                if obj.get("status") == "success":
                    succeeded = True
        if cancel.is_set():
            raise TranslationCancelled()
        if not succeeded:
            raise TranslationError(
                f"模型下载未完成：{name}",
                "请检查网络连接后重试，或选择更小的模型。",
                code="model_pull_failed",
            )

    def chat_stream(
        self,
        model: str,
        messages: list[dict[str, str]],
        cancel: threading.Event,
    ) -> Iterator[str]:
        self._validate_url()
        if cancel.is_set():
            raise TranslationCancelled()
        payload: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "options": dict(CHAT_OPTIONS),
            "keep_alive": "10m",
        }
        if _supports_thinking(model):
            payload["think"] = False
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._url("/api/chat"),
            data=data,
            headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
            method="POST",
        )
        try:
            response = self._open(request, timeout=self.chat_timeout)
        except urllib.error.HTTPError as exc:
            raise self._http_error(exc, model) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise self._connect_timeout_error() from exc
            raise self._transport_error(exc) from exc
        except TimeoutError as exc:
            # A timeout before the response headers arrived is a connection
            # problem (Ollama down / wrong address), not slow generation.
            raise self._connect_timeout_error() from exc
        except OSError as exc:
            raise self._transport_error(exc) from exc

        with closing(response):
            try:
                while True:
                    if cancel.is_set():
                        raise TranslationCancelled()
                    raw_line = response.readline()
                    if not raw_line:
                        break
                    if cancel.is_set():
                        raise TranslationCancelled()
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError as exc:
                        raise TranslationError(
                            "Ollama 返回了无法解析的流式数据",
                            "请确认 Ollama 正在运行且版本受支持，然后重试。",
                        ) from exc
                    if not isinstance(obj, dict):
                        continue
                    if obj.get("error"):
                        raise self._error_from_detail(str(obj["error"]), model)
                    message = obj.get("message")
                    content = message.get("content") if isinstance(message, dict) else None
                    if content:
                        yield str(content)
                    if obj.get("done"):
                        reason = obj.get("done_reason")
                        if reason == "length":
                            raise TranslationError(
                                "译文可能被截断了",
                                "输出达到了模型长度上限。请缩短原文，或分段翻译后重试。",
                            )
                        break
            except (TranslationError, TranslationCancelled):
                raise
            except TimeoutError as exc:
                raise self._transport_error(exc) from exc
            except (OSError, http.client.HTTPException) as exc:
                if cancel.is_set():
                    raise TranslationCancelled() from exc
                raise TranslationError(
                    "生成译文时连接中断",
                    "请确认 Ollama 仍在运行，然后重试。",
                ) from exc
