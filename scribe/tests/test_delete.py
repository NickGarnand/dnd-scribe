"""Deleting a session: local files go, Drive only on request, memory stays, and
nothing outside the expected folders is ever touched."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from scribe.config import DriveMode
from scribe.pipeline import process_session
from scribe.sessions import Session
from scribe.storage.delete import delete_session
from scribe.web.app import create_app
from tests.helpers import FakeEngine, FakeLLM, make_campaign, make_session


def processed(settings, tmp_path, drive: bool = True) -> Session:
    if drive:
        settings.drive_mode = DriveMode.FOLDER
        settings.drive_folder_path = tmp_path / "My Drive"
        settings.drive_folder_path.mkdir()
    make_campaign(settings)
    session = Session(make_session(settings))
    process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
    )
    return session


def test_delete_keeps_drive_and_memory_by_default(settings, tmp_path):
    session = processed(settings, tmp_path)
    outputs = session.load_status().outputs
    memory = list(settings.memory_dir.glob("*"))
    assert memory

    removed = delete_session(session, settings)

    assert not session.root.exists()
    assert not Path(outputs["library"]).exists()
    assert Path(outputs["drive_folder"]).exists()  # Drive copy kept unless asked
    assert "drive" not in removed
    assert all(p.exists() for p in memory)  # campaign memory is kept


def test_delete_can_include_drive_folder(settings, tmp_path):
    session = processed(settings, tmp_path)
    drive_copy = Path(session.load_status().outputs["drive_folder"])
    delete_session(session, settings, include_drive=True)
    assert not drive_copy.exists()
    assert drive_copy.parent.exists()  # the campaign folder (and its memory file) stays


def test_paths_outside_their_root_are_never_deleted(settings, tmp_path):
    session = processed(settings, tmp_path)
    outside = tmp_path / "precious"
    outside.mkdir()
    session.add_output("library", str(outside))
    session.add_output("drive_folder", str(outside))
    delete_session(session, settings, include_drive=True)
    assert outside.exists()
    assert not session.root.exists()


def test_delete_endpoint(settings, tmp_path):
    processed(settings, tmp_path, drive=False)
    settings.recorder_url = "http://127.0.0.1:1"
    c = TestClient(create_app(settings, start_worker=False))
    res = c.delete("/api/sessions/s1")
    assert res.status_code == 200 and "session" in res.json()["removed"]
    assert c.get("/api/sessions").json()["sessions"] == []
    missing = c.delete("/api/sessions/s1")
    assert missing.status_code == 400 and "not found" in missing.json()["problem"]
    assert c.delete("/api/sessions/..").status_code in (400, 404, 405)


def test_cannot_delete_while_processing(settings, tmp_path):
    processed(settings, tmp_path, drive=False)
    settings.recorder_url = "http://127.0.0.1:1"
    app = create_app(settings, start_worker=False)
    app.state.worker._pending.add("s1")
    res = TestClient(app).delete("/api/sessions/s1")
    assert res.status_code == 400 and "being processed" in res.json()["problem"]
    assert (settings.sessions_dir / "s1").exists()
