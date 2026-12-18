from __future__ import annotations

from transoverlay.system import secrets


def test_api_key_is_dpapi_encrypted_and_roundtrips(tmp_path, monkeypatch):
    monkeypatch.setenv("TRANSOVERLAY_CONFIG_DIR", str(tmp_path))
    key = "sk-test-not-a-real-key"
    secrets.save_api_key(key)
    path = secrets.api_key_path()
    assert path.exists()
    assert key.encode("utf-8") not in path.read_bytes()
    assert secrets.load_api_key() == key
    secrets.clear_api_key()
    assert secrets.load_api_key() == ""


def test_empty_key_clears_stored_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("TRANSOVERLAY_CONFIG_DIR", str(tmp_path))
    secrets.save_api_key("sk-one")
    secrets.save_api_key("")
    assert secrets.load_api_key() == ""
