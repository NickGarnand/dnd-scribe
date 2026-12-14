"""Publish a processed session as a tidy, human-friendly folder.

The working folder (``data/sessions/<id>``) is organised for the software. The
published copy is organised for people::

    DND Session Scribe/
      Curse of Strahd/
        Campaign memory.md
        Session 04 - 2026-12-14 - Into the Mists/
          Recap.md
          Transcript.md
          recap.json
          transcript.json

It always goes to ``data/library`` on this PC, and also to Google Drive when
DRIVE_MODE is ``folder`` (a Google Drive for Desktop folder) or ``api``.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from scribe.config import DriveMode, Settings
from scribe.errors import StorageError
from scribe.sessions import Session
from scribe.transcript import Transcript

log = logging.getLogger(__name__)

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str, limit: int = 80) -> str:
    """A folder name that's valid on Windows, macOS, Linux and Google Drive."""
    cleaned = _UNSAFE.sub("", name).strip().rstrip(".")
    return (cleaned[:limit].rstrip() or "Untitled").strip()


@dataclass
class PublishFile:
    relative: Path  # relative to the root folder (campaign/session/file)
    source: Path
    mime: str


def export_plan(session: Session, transcript: Transcript, memory_dir: Path) -> list[PublishFile]:
    title = None
    recap_json = session.output("recap.json")
    if recap_json.exists():
        try:
            title = json.loads(recap_json.read_text(encoding="utf-8")).get("title")
        except ValueError:
            title = None
    number = f"{transcript.session_number:02d}" if transcript.session_number else "??"
    date = transcript.started_at.astimezone().date().isoformat()
    session_folder = safe_name(f"Session {number} - {date}" + (f" - {title}" if title else ""))
    campaign_folder = Path(safe_name(transcript.campaign_name))
    folder = campaign_folder / session_folder

    candidates = [
        ("recap.md", "Recap.md", "text/markdown"),
        ("transcript.md", "Transcript.md", "text/markdown"),
        ("recap.json", "recap.json", "application/json"),
        ("transcript.json", "transcript.json", "application/json"),
    ]
    files = [
        PublishFile(folder / target, session.output(src), mime)
        for src, target, mime in candidates
        if session.output(src).exists()
    ]
    memory_md = memory_dir / f"{transcript.campaign_slug}.md"
    if memory_md.exists():
        files.append(
            PublishFile(campaign_folder / "Campaign memory.md", memory_md, "text/markdown")
        )
    return files


def copy_tree(files: list[PublishFile], root: Path) -> Path:
    for f in files:
        target = root / f.relative
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.tmp")
        shutil.copyfile(f.source, tmp)
        tmp.replace(target)
    return root / files[0].relative.parent if files else root


def publish_session(session: Session, transcript: Transcript, settings: Settings) -> dict[str, str]:
    """Publish to the local library and (if enabled) Google Drive. Returns output locations."""
    files = export_plan(session, transcript, settings.memory_dir)
    if not files:
        return {}
    outputs: dict[str, str] = {}

    local_root = settings.data_dir / "library" / safe_name(settings.drive_root_folder_name)
    outputs["library"] = str(copy_tree(files, local_root))

    if settings.drive_mode == DriveMode.FOLDER:
        base = settings.drive_folder_path
        if not base or not base.exists():
            raise StorageError(
                f"The Google Drive folder ({base}) can't be found.",
                "Make sure Google Drive for Desktop is running and signed in, and that "
                "DRIVE_FOLDER_PATH in .env points to a folder inside it. Then click 'Process again'.",
            )
        try:
            root = (
                base
                if base.name == settings.drive_root_folder_name
                else base / safe_name(settings.drive_root_folder_name)
            )
            outputs["drive_folder"] = str(copy_tree(files, root))
        except OSError as exc:
            raise StorageError(
                f"Couldn't copy the files into your Google Drive folder: {exc}",
                "Check that the drive is connected and has free space.",
            ) from exc
    elif settings.drive_mode == DriveMode.API:
        from scribe.storage.drive_api import DriveUploader

        outputs["drive"] = DriveUploader(settings).upload(files)
    log.info("Published %s: %s", session.id, outputs)
    return outputs
