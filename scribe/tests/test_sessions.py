from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from scribe.errors import ScribeError
from scribe.sessions import SessionInfo, SessionStore, Stage


def write_session(store_dir, sid, campaign="cos", start=None):
    root = store_dir / sid
    (root / "audio" / "222222222222222222").mkdir(parents=True)
    info = SessionInfo(id=sid, campaign=campaign, started_at=start or datetime.now(UTC))
    (root / "session.json").write_text(info.model_dump_json())
    return root


def test_list_and_numbering(settings):
    base = datetime(2026, 1, 1, tzinfo=UTC)
    write_session(settings.sessions_dir, "s1", start=base)
    write_session(settings.sessions_dir, "s2", start=base + timedelta(days=7))
    write_session(settings.sessions_dir, "other", campaign="lmop", start=base)
    store = SessionStore(settings.sessions_dir)
    assert [s.id for s, _ in store.list()][0] == "s2"
    assert store.next_session_number("cos", base + timedelta(days=7)) == 2
    assert store.next_session_number("cos", base) == 1


def test_utterance_files_sorted(settings):
    root = write_session(settings.sessions_dir, "s1")
    user = root / "audio" / "222222222222222222"
    for name in ("0000005000.ogg", "0000001000.ogg", "notanumber.ogg"):
        (user / name).write_bytes(b"")
    session = SessionStore(settings.sessions_dir).get("s1")
    assert [offset for _, offset, _ in session.utterance_files()] == [1000, 5000]


def test_status_roundtrip(settings):
    write_session(settings.sessions_dir, "s1")
    session = SessionStore(settings.sessions_dir).get("s1")
    session.set_status(Stage.TRANSCRIBING, 0.5, "Halfway")
    session.fail(ScribeError("Boom", "Try again"))
    status = session.load_status()
    assert status.stage == Stage.FAILED
    assert status.error == {"problem": "Boom", "fix": "Try again"}


def test_bad_session_id(settings):
    with pytest.raises(ScribeError):
        SessionStore(settings.sessions_dir).get("../etc")
