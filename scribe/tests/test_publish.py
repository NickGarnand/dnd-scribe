from __future__ import annotations

import pytest

from scribe.config import DriveMode
from scribe.errors import StorageError
from scribe.pipeline import process_session
from scribe.sessions import SessionStore
from scribe.storage.publish import safe_name
from tests.helpers import FakeEngine, FakeLLM, make_campaign, make_session


def run(settings):
    return process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
    )


def test_safe_name():
    assert safe_name('Session 1: "The Crypt"?') == "Session 1 The Crypt"
    assert safe_name("...") == "Untitled"


def test_publishes_tidy_local_library(settings):
    make_campaign(settings)
    make_session(settings)
    run(settings)
    folder = settings.data_dir / "library" / "DND Session Scribe" / "Curse of Strahd"
    session_dir = folder / "Session 01 - 2026-12-14 - Into the Mists"
    assert (session_dir / "Recap.md").exists() and (session_dir / "Transcript.md").exists()
    assert (session_dir / "recap.json").exists() and (session_dir / "transcript.json").exists()
    assert (folder / "Campaign memory.md").exists()
    outputs = SessionStore(settings.sessions_dir).get("s1").load_status().outputs
    assert outputs["library"].endswith("Into the Mists")


def test_drive_folder_mode(settings, tmp_path):
    make_campaign(settings)
    make_session(settings)
    drive = tmp_path / "My Drive"
    drive.mkdir()
    settings.drive_mode = DriveMode.FOLDER
    settings.drive_folder_path = drive
    run(settings)
    assert (drive / "DND Session Scribe" / "Curse of Strahd" / "Campaign memory.md").exists()


def test_drive_folder_missing_is_explained(settings, tmp_path):
    make_campaign(settings)
    make_session(settings)
    settings.drive_mode = DriveMode.FOLDER
    settings.drive_folder_path = tmp_path / "not-mounted"
    with pytest.raises(StorageError) as err:
        run(settings)
    assert "Google Drive for Desktop" in err.value.fix
    # Re-running after fixing it doesn't redo the transcript or recap.
    (tmp_path / "not-mounted").mkdir()
    llm = FakeLLM()
    process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=lambda s: llm
    )
    assert llm.calls == []


def test_drive_api_without_login_is_explained(settings):
    make_campaign(settings)
    make_session(settings)
    settings.drive_mode = DriveMode.API
    settings.google_token_file = settings.data_dir / "nope.json"
    with pytest.raises(StorageError) as err:
        run(settings)
    assert "drive-login" in err.value.fix
