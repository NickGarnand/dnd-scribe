from __future__ import annotations

from fastapi.testclient import TestClient
from pydantic import SecretStr

from scribe.pipeline import process_session
from scribe.web.app import create_app, render_markdown
from tests.helpers import DM, SAM, FakeEngine, FakeLLM, make_campaign, make_session


def client(settings) -> TestClient:
    settings.recorder_url = "http://127.0.0.1:1"  # nothing listens here
    return TestClient(create_app(settings, start_worker=False))


def test_markdown_is_sanitised():
    html = render_markdown(
        "**hi** <script>alert(1)</script> <img src=x onerror=alert(1)>\n\n> quote"
    )
    assert "<script>" not in html and "<img" not in html
    assert "<strong>hi</strong>" in html and "<blockquote>" in html


def test_index_and_health(settings):
    c = client(settings)
    assert "Session Scribe" in c.get("/").text
    assert c.get("/api/health").json()["ok"] is True
    assert c.get("/static/app.js").status_code == 200


def test_campaign_crud(settings):
    c = client(settings)
    body = {
        "name": "Lost Mine",
        "discord": {"guild_id": "123456789012345678"},
        "dm": {"name": "Nick", "discord_id": DM},
        "players": [{"name": "Sam", "character": "Ireena", "discord_id": SAM}],
        "vocabulary": ["Phandalin"],
        "excluded": [],
        "language": "en",
    }
    r = c.post("/api/campaigns", json=body)
    assert r.status_code == 200 and r.json()["slug"] == "lost-mine"
    assert c.post("/api/campaigns", json=body).status_code == 400  # duplicate

    body["name"] = "Lost Mine of Phandelver"
    r = c.put("/api/campaigns/lost-mine", json=body)
    assert r.json()["slug"] == "lost-mine"  # slug is stable when renamed
    assert c.get("/api/campaigns/lost-mine").json()["name"] == "Lost Mine of Phandelver"

    bad = dict(body, players=[{"name": "X", "discord_id": "not-an-id"}])
    r = c.put("/api/campaigns/lost-mine", json=bad)
    assert r.status_code == 400 and "discord_id" in r.json()["problem"]


def test_sessions_list_detail_and_downloads(settings):
    make_campaign(settings)
    make_session(settings)
    process_session(
        "s1", settings=settings, engine_factory=lambda s: FakeEngine(), llm_factory=FakeLLM
    )
    c = client(settings)
    sessions = c.get("/api/sessions").json()["sessions"]
    assert sessions[0]["title"] == "Into the Mists" and sessions[0]["status"]["stage"] == "done"
    detail = c.get("/api/sessions/s1").json()
    assert "<h2>Play-by-play</h2>" in detail["recap_html"]
    assert c.get("/api/sessions/s1/files/recap.md").status_code == 200
    assert c.get("/api/sessions/s1/files/session.json").status_code == 404  # not on the allow-list
    assert c.get("/api/sessions/..%2Fetc/files/recap.md").status_code in (400, 404)


def test_recorder_down_is_explained(settings):
    make_campaign(settings)
    c = client(settings)
    r = c.get("/api/recordings").json()
    assert "isn't running" in r["recorder_error"]["problem"]
    r = c.post("/api/recordings/start", json={"campaign": "curse-of-strahd"})
    assert r.status_code == 400  # no guild set yet -> friendly config error
    assert "Discord server" in r.json()["problem"]
    checks = c.get("/api/setup").json()["checks"]
    assert checks[0]["name"] == "Discord bot" and checks[0]["level"] == "fail"


def test_recorded_callback_requires_token(settings):
    make_campaign(settings)
    make_session(settings)
    settings.internal_api_token = SecretStr("s3cret")
    settings.auto_process = True
    app = create_app(settings, start_worker=False)
    c = TestClient(app)
    assert c.post("/api/sessions/s1/recorded").status_code == 401
    r = c.post("/api/sessions/s1/recorded", headers={"authorization": "Bearer s3cret"})
    assert r.json() == {"queued": True}
    assert app.state.worker.is_busy("s1")
    # Queuing twice is a no-op.
    assert c.post("/api/sessions/s1/process").json() == {"queued": False}


def test_worker_processes_queue(settings):
    from scribe.worker import Worker

    make_campaign(settings)
    make_session(settings)
    seen = []
    worker = Worker(settings, process=lambda sid, force_recap: seen.append((sid, force_recap)))
    worker.start()
    assert worker.enqueue_unprocessed() == ["s1"]
    worker.join()
    assert seen == [("s1", False)]
    assert not worker.is_busy("s1")
