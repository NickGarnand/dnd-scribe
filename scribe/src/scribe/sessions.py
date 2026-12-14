"""Recorded sessions on disk and their processing status.

Folder layout for one session (the recorder creates the first two items)::

    data/sessions/<session_id>/
        session.json            # written by the recorder: who, when, which campaign
        audio/<discord_id>/<offset_ms>.ogg   # one file per speaking burst
        transcribe_manifest.json   # per-utterance results, used to resume
        status.json             # processing stage + progress, read by the UI
        transcript.json / transcript.md
        recap.json / recap.md

The session folder is the unit of work: everything needed to re-run processing is
inside it, which also makes it easy to move to a cloud host later.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field

from scribe.errors import ScribeError
from scribe.jsonio import read_json, write_json_atomic

log = logging.getLogger(__name__)


class RecordingState(StrEnum):
    RECORDING = "recording"
    RECORDED = "recorded"
    FAILED = "failed"


class Stage(StrEnum):
    WAITING = "waiting"  # recorded, not processed yet
    TRANSCRIBING = "transcribing"
    RECAPPING = "recapping"
    UPLOADING = "uploading"
    DONE = "done"
    FAILED = "failed"


class Participant(BaseModel):
    display_name: str
    username: str | None = None


class SessionInfo(BaseModel):
    """Contents of ``session.json``. Written by the recorder; Scribe only adds fields."""

    id: str
    campaign: str
    guild_id: str | None = None
    voice_channel_id: str | None = None
    text_channel_id: str | None = None
    started_at: datetime
    ended_at: datetime | None = None
    state: RecordingState = RecordingState.RECORDING
    participants: dict[str, Participant] = Field(default_factory=dict)
    # Users in the channel who were NOT recorded, with the reason (privacy audit trail).
    skipped: dict[str, str] = Field(default_factory=dict)
    started_by: str | None = None
    # True when the recorder crashed or lost the voice connection mid-session.
    interrupted: bool = False
    session_number: int | None = None


class SessionStatus(BaseModel):
    stage: Stage = Stage.WAITING
    progress: float = 0.0  # 0..1 within the current stage
    message: str = ""
    error: dict[str, str | None] | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    outputs: dict[str, str] = Field(default_factory=dict)  # e.g. {"drive": "https://..."}


class Session:
    """A handle on one session folder."""

    def __init__(self, root: Path) -> None:
        self.root = root

    # --- paths ---------------------------------------------------------------
    @property
    def id(self) -> str:
        return self.root.name

    @property
    def info_path(self) -> Path:
        return self.root / "session.json"

    @property
    def audio_dir(self) -> Path:
        return self.root / "audio"

    @property
    def status_path(self) -> Path:
        return self.root / "status.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "transcribe_manifest.json"

    def output(self, name: str) -> Path:
        return self.root / name

    # --- info ----------------------------------------------------------------
    def load_info(self) -> SessionInfo:
        raw = read_json(self.info_path)
        if raw is None:
            raise ScribeError(
                f"Session {self.id} has no session.json, so it can't be processed.",
                "This folder was probably not created by the recorder. Delete it or "
                "re-record the session.",
            )
        return SessionInfo.model_validate(raw)

    def save_info(self, info: SessionInfo) -> None:
        write_json_atomic(self.info_path, info.model_dump(mode="json"))

    # --- status --------------------------------------------------------------
    def load_status(self) -> SessionStatus:
        raw = read_json(self.status_path)
        return SessionStatus.model_validate(raw) if raw else SessionStatus()

    def set_status(self, stage: Stage, progress: float = 0.0, message: str = "", **extra) -> None:
        status = self.load_status()
        status.stage = stage
        status.progress = max(0.0, min(1.0, progress))
        status.message = message
        status.updated_at = datetime.now(UTC)
        if stage != Stage.FAILED:
            status.error = None
        for key, value in extra.items():
            setattr(status, key, value)
        write_json_atomic(self.status_path, status.model_dump(mode="json"))

    def fail(self, error: ScribeError) -> None:
        self.set_status(Stage.FAILED, 0.0, error.problem, error=error.to_dict())

    def add_output(self, key: str, value: str) -> None:
        status = self.load_status()
        status.outputs[key] = value
        write_json_atomic(self.status_path, status.model_dump(mode="json"))

    # --- audio ---------------------------------------------------------------
    def utterance_files(self) -> list[tuple[str, int, Path]]:
        """All recorded utterances as ``(discord_id, offset_ms, path)``, in time order."""
        items: list[tuple[str, int, Path]] = []
        if not self.audio_dir.exists():
            return items
        for user_dir in self.audio_dir.iterdir():
            if not user_dir.is_dir():
                continue
            for file in user_dir.glob("*.ogg"):
                try:
                    offset = int(file.stem)
                except ValueError:
                    log.warning("Ignoring unexpected audio file %s", file)
                    continue
                items.append((user_dir.name, offset, file))
        items.sort(key=lambda item: (item[1], item[0]))
        return items


class SessionStore:
    def __init__(self, sessions_dir: Path) -> None:
        self.sessions_dir = sessions_dir

    def get(self, session_id: str) -> Session:
        # Session ids come from URLs; refuse anything that could escape the folder.
        if not session_id or "/" in session_id or "\\" in session_id or session_id.startswith("."):
            raise ScribeError(f"'{session_id}' is not a valid session id.")
        root = self.sessions_dir / session_id
        if not root.is_dir():
            raise ScribeError(f"Session '{session_id}' was not found.")
        return Session(root)

    def list(self) -> list[tuple[Session, SessionInfo]]:
        if not self.sessions_dir.exists():
            return []
        result = []
        for root in self.sessions_dir.iterdir():
            if not root.is_dir() or root.name.startswith("."):
                continue
            session = Session(root)
            try:
                result.append((session, session.load_info()))
            except Exception as exc:  # a damaged folder must not break the list
                log.warning("Skipping session folder %s: %s", root.name, exc)
        result.sort(key=lambda pair: pair[1].started_at, reverse=True)
        return result

    def next_session_number(self, campaign: str, before: datetime) -> int:
        """The next number for a campaign: one more than the highest earlier session.

        Using the highest number (not a count) means deleting the latest session
        frees its number for the next one, while deleting an older session never
        makes two sessions share a number. Earlier sessions not numbered yet (still
        waiting to be processed) still count, so they keep their place in line.
        """
        earlier = [
            info
            for _, info in self.list()
            if info.campaign == campaign
            and info.started_at < before
            and info.state != RecordingState.FAILED
        ]
        highest = max((info.session_number or 0 for info in earlier), default=0)
        return max(highest, len(earlier)) + 1
