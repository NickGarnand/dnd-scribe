"""The Scribe web app: a local, soundboard-style UI for the DM plus a small JSON API.

Runs on http://localhost:8000 by default and is only reachable from this PC
(WEB_HOST=127.0.0.1). Pages are plain HTML/JS in ``static/``; everything they do
goes through the ``/api`` routes below.
"""

from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx
import markdown as md
from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from scribe import __version__
from scribe.campaigns import Campaign, CampaignStore, slugify
from scribe.config import Settings, get_settings
from scribe.doctor import run_checks
from scribe.errors import ConfigError, ScribeError
from scribe.jsonio import read_json
from scribe.logging_setup import setup_logging
from scribe.pipeline import session_lock
from scribe.recap.memory import CampaignMemory
from scribe.sessions import RecordingState, SessionStore
from scribe.storage.delete import delete_session
from scribe.worker import Worker

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"

# Files a DM can download from a session folder (an allow-list, never a raw path).
DOWNLOADS = {
    "recap.md": "text/markdown",
    "recap.json": "application/json",
    "transcript.md": "text/markdown",
    "transcript.json": "application/json",
}


def render_markdown(text: str) -> str:
    """Markdown -> HTML for the viewer. Raw HTML in the source is escaped first, so
    nothing in a transcript or recap can inject scripts into the page."""
    safe = text.replace("&", "&amp;").replace("<", "&lt;")
    return md.markdown(safe, extensions=["tables", "sane_lists"])


class RecorderClient:
    """Talks to the recorder's local control API."""

    def __init__(self, settings: Settings) -> None:
        token = (
            settings.internal_api_token.get_secret_value() if settings.internal_api_token else ""
        )
        self._client = httpx.Client(
            base_url=settings.recorder_url,
            timeout=40.0,  # joining a voice channel can take a while
            headers={"authorization": f"Bearer {token}"} if token else {},
        )

    def call(self, method: str, path: str, json: dict | None = None) -> Any:
        try:
            res = self._client.request(method, path, json=json)
        except httpx.HTTPError as exc:
            raise ScribeError(
                "The Discord recorder isn't running.",
                "Start everything with the start script (or 'docker compose up -d'). "
                "If it is running, check RECORDER_URL in .env.",
            ) from exc
        data = (
            res.json() if res.headers.get("content-type", "").startswith("application/json") else {}
        )
        if res.status_code == 401:
            raise ScribeError(
                "The recorder refused Scribe's request.",
                "INTERNAL_API_TOKEN must be identical for both. Re-run the setup script to fix it.",
            )
        if res.status_code >= 400:
            raise ScribeError(data.get("error") or f"Recorder error {res.status_code}")
        return data


def create_app(settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level, settings.data_dir / "logs")
    settings.ensure_dirs()
    sessions = SessionStore(settings.sessions_dir)
    campaigns = CampaignStore(settings.campaigns_dir)
    worker = Worker(settings)
    recorder = RecorderClient(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if start_worker:
            worker.start()
            if settings.auto_process:
                worker.enqueue_unprocessed()
        yield

    app = FastAPI(title="DND Session Scribe", version=__version__, lifespan=lifespan)
    app.state.worker = worker
    app.state.settings = settings

    @app.exception_handler(ScribeError)
    async def _friendly(_: Request, exc: ScribeError):
        return JSONResponse(status_code=400, content={"problem": exc.problem, "fix": exc.fix})

    def internal_auth(request: Request) -> None:
        """Calls from the recorder must carry the shared token when one is configured."""
        token = (
            settings.internal_api_token.get_secret_value() if settings.internal_api_token else ""
        )
        if not token:
            return
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(given, token):
            raise HTTPException(status_code=401, detail="Unauthorized")

    # --- pages -------------------------------------------------------------------
    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # --- health and setup --------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.get("/api/setup")
    def setup_checks():
        checks = [c.__dict__ for c in run_checks(settings)]
        try:
            rec = recorder.call("GET", "/health")
            discord = rec.get("discord")
            checks.insert(
                0,
                {
                    "name": "Discord bot",
                    "level": "ok" if discord == "ready" else "warn",
                    "message": "Connected to Discord."
                    if discord == "ready"
                    else "The recorder is running but not connected to Discord yet.",
                    "fix": None
                    if discord == "ready"
                    else "Check DISCORD_TOKEN in .env and the recorder log.",
                },
            )
        except ScribeError as exc:
            checks.insert(
                0, {"name": "Discord bot", "level": "fail", "message": exc.problem, "fix": exc.fix}
            )
        return {"checks": checks, "version": __version__}

    # --- recording ---------------------------------------------------------------
    @app.get("/api/recordings")
    def recordings():
        try:
            return recorder.call("GET", "/status")
        except ScribeError as exc:
            return {"recordings": [], "recorder_error": exc.to_dict()}

    @app.post("/api/recordings/start")
    def start_recording(payload: Annotated[dict, Body()]):
        campaign = campaigns.get(str(payload.get("campaign", "")))
        if not campaign.discord.guild_id:
            raise ConfigError(
                f"'{campaign.name}' has no Discord server set.",
                "Edit the campaign and choose its Discord server, then try again.",
            )
        body = {"guildId": campaign.discord.guild_id, "campaign": campaign.slug}
        if payload.get("voiceChannelId") or campaign.discord.voice_channel_id:
            body["voiceChannelId"] = (
                payload.get("voiceChannelId") or campaign.discord.voice_channel_id
            )
        return recorder.call("POST", "/recordings/start", body)

    @app.post("/api/recordings/stop")
    def stop_recording(payload: Annotated[dict, Body()]):
        return recorder.call(
            "POST", "/recordings/stop", {"guildId": str(payload.get("guildId", ""))}
        )

    @app.get("/api/discord/guilds")
    def discord_guilds():
        return recorder.call("GET", "/guilds")

    # --- sessions ----------------------------------------------------------------
    def session_summary(session, info) -> dict:
        status = session.load_status()
        recap = read_json(session.output("recap.json")) or {}
        return {
            "id": info.id,
            "campaign": info.campaign,
            "session_number": info.session_number,
            "started_at": info.started_at.isoformat(),
            "ended_at": info.ended_at.isoformat() if info.ended_at else None,
            "state": info.state,
            "interrupted": info.interrupted,
            "participants": {k: v.display_name for k, v in info.participants.items()},
            "skipped": info.skipped,
            "status": status.model_dump(mode="json"),
            "busy": worker.is_busy(info.id),
            "title": recap.get("title"),
            "tldr": recap.get("tldr"),
            "files": [name for name in DOWNLOADS if session.output(name).exists()],
        }

    @app.get("/api/sessions")
    def list_sessions(campaign: str | None = None):
        return {
            "sessions": [
                session_summary(s, i)
                for s, i in sessions.list()
                if campaign is None or i.campaign == campaign
            ]
        }

    @app.get("/api/sessions/{session_id}")
    def get_session(session_id: str):
        session = sessions.get(session_id)
        data = session_summary(session, session.load_info())
        for name in ("recap", "transcript"):
            path = session.output(f"{name}.md")
            data[f"{name}_html"] = (
                render_markdown(path.read_text(encoding="utf-8")) if path.exists() else None
            )
        return data

    @app.get("/api/sessions/{session_id}/files/{name}")
    def download(session_id: str, name: str):
        if name not in DOWNLOADS:
            raise HTTPException(404)
        path = sessions.get(session_id).output(name)
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type=DOWNLOADS[name], filename=f"{session_id}-{name}")

    @app.post("/api/sessions/{session_id}/process")
    def process(session_id: str, redo_recap: bool = False):
        sessions.get(session_id)  # 404-style friendly error if missing
        queued = worker.enqueue(session_id, redo_recap=redo_recap)
        return {"queued": queued}

    @app.delete("/api/sessions/{session_id}")
    def delete(session_id: str, include_drive: bool = False):
        """Delete a session's audio, transcript and recap (and optionally the Drive copy)."""
        session = sessions.get(session_id)
        info = session.load_info()
        if info.state == RecordingState.RECORDING:
            # A crashed recorder can leave a session marked "recording", so ask the
            # recorder whether it is really still live before refusing.
            try:
                live = recorder.call("GET", "/status").get("recordings", [])
            except ScribeError:
                live = []  # recorder not running, so nothing can be writing here
            if any(r.get("id") == session_id for r in live):
                raise ScribeError(
                    "This session is still recording.",
                    "Stop the recording first, then delete it.",
                )
        if worker.is_busy(session_id):
            raise ScribeError(
                "This session is being processed right now.",
                "Wait for processing to finish, then delete it.",
            )
        # The processing lock also stops a CLI 'scribe process' run racing the delete.
        with session_lock(session):
            removed = delete_session(session, settings, include_drive=include_drive)
        log.info("Deleted session %s (%s)", session_id, ", ".join(removed))
        return {"deleted": session_id, "removed": removed}

    @app.post("/api/sessions/{session_id}/recorded", dependencies=[Depends(internal_auth)])
    def recorded(session_id: str):
        """Called by the recorder when a recording stops."""
        sessions.get(session_id)
        queued = worker.enqueue(session_id) if settings.auto_process else False
        return {"queued": queued}

    # --- campaigns -----------------------------------------------------------------
    @app.get("/api/campaigns")
    def list_campaigns():
        return {
            "campaigns": [c.model_dump(mode="json") | {"slug": c.slug} for c in campaigns.list()]
        }

    @app.get("/api/campaigns/{slug}")
    def get_campaign(slug: str):
        c = campaigns.get(slug)
        memory = CampaignMemory.load(settings.memory_dir, slug)
        return c.model_dump(mode="json") | {
            "slug": c.slug,
            "memory_html": None if memory.is_empty else render_markdown(memory.to_markdown()),
        }

    @app.post("/api/campaigns")
    def create_campaign(payload: Annotated[dict, Body()]):
        campaign = _validate_campaign(payload)
        campaign.slug = slugify(campaign.name)
        if (settings.campaigns_dir / f"{campaign.slug}.yaml").exists():
            raise ConfigError(
                f"A campaign called '{campaign.name}' already exists.", "Pick a different name."
            )
        saved = campaigns.save(campaign)
        return saved.model_dump(mode="json") | {"slug": saved.slug}

    @app.put("/api/campaigns/{slug}")
    def update_campaign(slug: str, payload: Annotated[dict, Body()]):
        campaigns.get(slug)  # must exist
        campaign = _validate_campaign(payload)
        campaign.slug = slug  # the file name (id) never changes, so history stays linked
        saved = campaigns.save(campaign)
        return saved.model_dump(mode="json") | {"slug": saved.slug}

    def _validate_campaign(payload: dict) -> Campaign:
        from pydantic import ValidationError

        payload = {k: v for k, v in payload.items() if k not in ("slug", "memory_html")}
        try:
            return Campaign.model_validate(payload)
        except ValidationError as exc:
            err = exc.errors()[0]
            where = ".".join(str(p) for p in err["loc"])
            raise ConfigError(f"Campaign field '{where}': {err['msg']}") from exc

    return app
