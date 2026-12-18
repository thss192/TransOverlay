from __future__ import annotations

from transoverlay import paths


def test_first_writable_dir_skips_unwritable_candidate(tmp_path):
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    good = tmp_path / "good"
    assert paths._first_writable_dir([blocked, good]) == good
    assert not list(good.glob(".write_test_*"))


def test_config_dir_uses_portable_fallback_when_appdata_is_blocked(tmp_path, monkeypatch):
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    portable = tmp_path / "portable-transoverlay-data"
    monkeypatch.setenv("APPDATA", str(blocked))
    monkeypatch.setenv("LOCALAPPDATA", str(blocked))
    monkeypatch.delenv("TRANSOVERLAY_CONFIG_DIR", raising=False)
    monkeypatch.setattr(paths, "_portable_data_dir", lambda: portable)
    assert paths.config_dir() == portable
    assert portable.is_dir()
