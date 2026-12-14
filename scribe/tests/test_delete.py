"""Deleting a session: local files go, Drive only on request, memory forgets it,
session numbers are freed, and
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


def test_delete_keeps_drive_by_default(settings, tmp_path):
    session = processed(settings, tmp_path)
    outputs = session.load_status().outputs
    memory = list(settings.memory_dir.glob("*"))
    assert memory

    removed = delete_session(session, settings)

    assert not session.root.exists()
    assert not Path(outputs["library"]).exists()
    assert Path(outputs["drive_folder"]).exists()  # Drive copy kept unless asked
    assert "drive" not in removed
    assert all(p.exists() for p in memory)  # the memory files stay (minus this session)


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


def test_memory_forgets_only_what_the_session_added(settings):
    from scribe.recap.memory import CampaignMemory, Entry, TimelineEntry

    m = CampaignMemory(campaign="c")
    m.npcs = {
        "ismark": Entry(name="Ismark", description="", first_session=1, last_session=2),
        "test npc": Entry(name="Test NPC", description="", first_session=2, last_session=2),
    }
    m.timeline = [
        TimelineEntry(session=1, date="d", title="One", summary=""),
        TimelineEntry(session=2, date="d", title="Two", summary=""),
    ]
    assert m.forget_session(2)
    assert list(m.npcs) == ["ismark"]  # also seen in session 1: kept
    assert [t.session for t in m.timeline] == [1]
    assert not m.forget_session(2)  # nothing left to forget


def test_delete_removes_the_session_from_memory(settings, tmp_path):
    from scribe.recap.memory import CampaignMemory

    session = processed(settings, tmp_path, drive=False)
    info = session.load_info()
    assert info.session_number == 1
    before = CampaignMemory.load(settings.memory_dir, info.campaign)
    assert any(t.session == 1 for t in before.timeline)
    delete_session(session, settings)
    after = CampaignMemory.load(settings.memory_dir, info.campaign)
    assert not any(t.session == 1 for t in after.timeline)


def _numbered(settings, sid: str, hour: int, number: int | None):
    from datetime import UTC, datetime

    session = Session(make_session(settings, sid=sid))
    info = session.load_info()
    info.started_at = datetime(2026, 12, 14, hour, 0, tzinfo=UTC)
    info.session_number = number
    session.save_info(info)
    return session


def test_session_numbers_after_delete(settings):
    from datetime import UTC, datetime

    from scribe.sessions import SessionStore

    store = SessionStore(settings.sessions_dir)
    later = datetime(2026, 12, 15, tzinfo=UTC)
    _numbered(settings, "a", 10, 1)
    b = _numbered(settings, "b", 11, 2)
    c = _numbered(settings, "c", 12, 3)
    assert store.next_session_number("curse-of-strahd", later) == 4

    delete_session(c, settings)  # deleting the latest frees its number
    assert store.next_session_number("curse-of-strahd", later) == 3

    # Deleting an older one never makes two sessions share a number.
    _numbered(settings, "c", 12, 3)
    delete_session(b, settings)
    assert store.next_session_number("curse-of-strahd", later) == 4
