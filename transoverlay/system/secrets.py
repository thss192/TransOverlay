"""Windows DPAPI storage for the optional remote API key.

The key is encrypted with the current Windows user's DPAPI master key and
written next to the writable config directory.  It is never stored in
config.json, logged, or included in UI error messages.
"""

from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from pathlib import Path

from ..paths import config_dir

logger = logging.getLogger(__name__)
_ENTROPY = b"TransOverlay.remote-api-key.v1"
_FILE_NAME = "api_key.dpapi"


class SecretError(Exception):
    pass


if os.name == "nt":
    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DataBlob),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data, len(data))
        return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    def _protect(data: bytes, description: str) -> bytes:
        in_blob, in_buffer = _blob(data)
        entropy_blob, entropy_buffer = _blob(_ENTROPY)
        out = _DataBlob()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob), description, ctypes.byref(entropy_blob), None, None, 1, ctypes.byref(out)
        )
        if not ok:
            raise SecretError(f"Windows DPAPI 加密失败（错误 {ctypes.get_last_error()}）")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)
            # Keep local buffers alive until after the API call.
            del in_buffer, entropy_buffer

    def _unprotect(data: bytes) -> bytes:
        in_blob, in_buffer = _blob(data)
        entropy_blob, entropy_buffer = _blob(_ENTROPY)
        out = _DataBlob()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob), None, ctypes.byref(entropy_blob), None, None, 1, ctypes.byref(out)
        )
        if not ok:
            raise SecretError(f"Windows DPAPI 解密失败（错误 {ctypes.get_last_error()}）")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            _kernel32.LocalFree(out.pbData)
            del in_buffer, entropy_buffer


def api_key_path() -> Path:
    return config_dir() / _FILE_NAME


def save_api_key(api_key: str) -> None:
    key = (api_key or "").strip()
    if not key:
        clear_api_key()
        return
    if os.name != "nt":
        raise SecretError("远程 API 密钥加密目前只支持 Windows。")
    encrypted = _protect(key.encode("utf-8"), "TransOverlay remote API key")
    path = api_key_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(encrypted)


def load_api_key() -> str:
    if os.name != "nt":
        return ""
    path = api_key_path()
    try:
        encrypted = path.read_bytes()
    except FileNotFoundError:
        return ""
    except OSError as exc:
        logger.warning("无法读取已保存的 API 密钥文件: %s", exc)
        return ""
    try:
        return _unprotect(encrypted).decode("utf-8")
    except (SecretError, OSError, UnicodeDecodeError) as exc:
        logger.warning("无法解密已保存的 API 密钥: %s", exc)
        return ""


def clear_api_key() -> None:
    try:
        api_key_path().unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("无法删除已保存的 API 密钥: %s", exc)
