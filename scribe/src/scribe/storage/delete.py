"""Delete a session: its audio, transcript and recap, and optionally the Drive copy.

What is removed:
- ``data/sessions/<id>/`` (raw audio, transcript, recap, caches, status);
- the tidy copy in ``data/library/...`` (only the session's own folder);
- with ``include_drive=True``: the session folder in Google Drive. In ``folder``
  mode the files are deleted from the synced folder, so Google Drive moves them
  to its Trash; in ``api`` mode the folder is moved to Drive's Trash. Either way
  they can be restored from Drive's Trash for 30 days.

Campaign memory: the session's timeline entry is removed, and so are NPCs, places
and quests that appeared only in that session. Anything other sessions also
mention is kept. This matters because session numbers are reused: deleting the
latest session frees its number (see ``SessionStore.next_session_number``), so a
stale "Session 3" timeline entry must not linger for the next Session 3.

Every path is checked to be inside the folder it should be in before anything is
deleted, so a damaged status file can never point the delete somewhere else.
"""

from __future__ import annotations

import logging
import re
import shutil
from pathlib import Path

from scribe.config import DriveMode, Settings
from scribe.errors import StorageError
from scribe.recap.memory import CampaignMemory
from scribe.sessions import Session

log = logging.getLogger(__name__)

_DRIVE_FOLDER_URL = re.compile(r"/folders/([A-Za-z0-9_-]+)")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return False
    return path.resolve() != root.resolve()


def _remove_tree(path: Path, root: Path, what: str) -> bool:
    """rmtree ``path`` only if it is strictly inside ``root``. Returns True if removed."""
    if not path.exists():
        return False
    if not _inside(path, root):
        log.warning("Not deleting %s: it is outside %s", path, root)
        return False
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise StorageError(
            f"Couldn't delete the {what} at {path}: {exc}",
            "Close any program that has these files open (an editor, Explorer preview), "
            "then try again.",
        ) from exc
    log.info("Deleted %s: %s", what, path)
    return True


def delete_session(session: Session, settings: Settings, include_drive: bool = False) -> dict:
    """Delete one session. Returns what was removed, for the UI and the log."""
    outputs = session.load_status().outputs
    removed: dict[str, str] = {}

    # Drive first: if it fails, nothing local is gone yet and the DM can retry.
    if include_drive:
        if settings.drive_mode == DriveMode.FOLDER and outputs.get("drive_folder"):
            base = settings.drive_folder_path
            if base and _remove_tree(Path(outputs["drive_folder"]), base, "Google Drive copy"):
                removed["drive"] = outputs["drive_folder"]
        elif settings.drive_mode == DriveMode.API and outputs.get("drive"):
            match = _DRIVE_FOLDER_URL.search(outputs["drive"])
            if match:
                from scribe.storage.drive_api import DriveUploader

                DriveUploader(settings).trash(match.group(1))
                removed["drive"] = outputs["drive"]

    library_root = settings.data_dir / "library"
    if outputs.get("library") and _remove_tree(
        Path(outputs["library"]), library_root, "library copy"
    ):
        removed["library"] = outputs["library"]

    info = session.load_info()
    if info.session_number:
        memory = CampaignMemory.load(settings.memory_dir, info.campaign)
        if memory.forget_session(info.session_number):
            memory.save(settings.memory_dir)
            removed["memory"] = f"session {info.session_number}"

    if not _remove_tree(session.root, settings.sessions_dir, "session"):
        raise StorageError(
            f"Session {session.id} couldn't be deleted.",
            "Check that the data folder is writable, then try again.",
        )
    removed["session"] = str(session.root)
    return removed
