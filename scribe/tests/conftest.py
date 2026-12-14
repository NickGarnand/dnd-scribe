from __future__ import annotations

import pytest

from scribe.config import Settings, get_settings


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    """Settings pointing at a throwaway folder, isolated from any real .env."""
    for key in ("ANTHROPIC_API_KEY", "DRIVE_MODE", "TRANSCRIPTION_ENGINE"):
        monkeypatch.delenv(key, raising=False)
    get_settings.cache_clear()
    s = Settings(
        _env_file=None,
        data_dir=tmp_path / "data",
        campaigns_dir=tmp_path / "campaigns",
    )
    s.ensure_dirs()
    return s
