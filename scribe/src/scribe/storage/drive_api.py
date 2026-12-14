"""Upload to Google Drive with the Drive API (DRIVE_MODE=api).

Use this when Scribe runs somewhere without Google Drive for Desktop (a server,
the cloud, Docker on Linux). On a normal Windows/Mac PC, DRIVE_MODE=folder is
simpler: it just copies files into your synced Drive folder.

Permissions: the app asks only for the ``drive.file`` scope, which lets it see
and change files *it created* and nothing else in your Drive.

One-time sign-in: ``scribe drive-login`` opens a Google consent page and saves
a refresh token to config/google/token.json (never commit that file).
"""

from __future__ import annotations

import logging
from pathlib import Path

from scribe.config import Settings
from scribe.errors import StorageError
from scribe.storage.publish import PublishFile, safe_name

log = logging.getLogger(__name__)

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
FOLDER_MIME = "application/vnd.google-apps.folder"


def _q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def login(settings: Settings, port: int = 8090, open_browser: bool = True) -> Path:
    """Run the OAuth consent flow and save the token. Used by ``scribe drive-login``."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    secret = settings.google_client_secret_file
    if not secret.exists():
        raise StorageError(
            f"Google client file not found at {secret}.",
            "Follow docs/google-drive.md to download it from Google Cloud Console.",
        )
    flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
    # bind_addr 0.0.0.0 lets the redirect reach a Docker container on a published port.
    creds = flow.run_local_server(
        host="localhost", bind_addr="0.0.0.0", port=port, open_browser=open_browser
    )
    settings.google_token_file.parent.mkdir(parents=True, exist_ok=True)
    settings.google_token_file.write_text(creds.to_json(), encoding="utf-8")
    return settings.google_token_file


class DriveUploader:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.service = self._service()

    def _service(self):
        from google.auth.exceptions import RefreshError
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build

        token = self.settings.google_token_file
        if not token.exists():
            raise StorageError(
                "Scribe isn't signed in to Google Drive yet.",
                "Run 'scribe drive-login' once (see docs/google-drive.md), then click 'Process again'.",
            )
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
        if not creds.valid:
            try:
                creds.refresh(Request())
            except RefreshError as exc:
                raise StorageError(
                    "Google Drive sign-in has expired or was revoked.",
                    "Run 'scribe drive-login' again, then click 'Process again'.",
                ) from exc
            token.write_text(creds.to_json(), encoding="utf-8")
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    def _find(self, name: str, parent: str | None, folder: bool) -> str | None:
        query = [f"name = '{_q(name)}'", "trashed = false"]
        query.append(f"mimeType {'=' if folder else '!='} '{FOLDER_MIME}'")
        if parent:
            query.append(f"'{parent}' in parents")
        found = (
            self.service.files()
            .list(q=" and ".join(query), fields="files(id)", pageSize=1, spaces="drive")
            .execute()
            .get("files", [])
        )
        return found[0]["id"] if found else None

    def _folder(self, name: str, parent: str | None) -> str:
        existing = self._find(name, parent, folder=True)
        if existing:
            return existing
        body = {"name": name, "mimeType": FOLDER_MIME, **({"parents": [parent]} if parent else {})}
        return self.service.files().create(body=body, fields="id").execute()["id"]

    def trash(self, folder_id: str) -> None:
        """Move a session folder Scribe created to Drive's Trash (restorable for 30 days)."""
        from googleapiclient.errors import HttpError

        try:
            self.service.files().update(fileId=folder_id, body={"trashed": True}).execute()
        except HttpError as exc:
            status = getattr(exc.resp, "status", "?")
            if status == 404:
                return  # already deleted in Drive: nothing to do
            raise StorageError(
                f"Google Drive refused to delete the session folder (HTTP {status}).",
                "Nothing was deleted. Run 'scribe drive-login' again, or untick "
                "'Also delete from Google Drive' and delete it in Drive yourself.",
            ) from exc

    def upload(self, files: list[PublishFile]) -> str:
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        try:
            root = self._folder(safe_name(self.settings.drive_root_folder_name), None)
            folder_ids: dict[Path, str] = {Path("."): root}
            session_folder_id = root
            for f in files:
                parent = root
                path = Path(".")
                for part in f.relative.parent.parts:
                    path = path / part
                    if path not in folder_ids:
                        folder_ids[path] = self._folder(part, parent)
                    parent = folder_ids[path]
                media = MediaFileUpload(str(f.source), mimetype=f.mime, resumable=False)
                existing = self._find(f.relative.name, parent, folder=False)
                if existing:
                    # Re-processing a session updates files in place (keeps links stable).
                    self.service.files().update(fileId=existing, media_body=media).execute()
                else:
                    body = {"name": f.relative.name, "parents": [parent]}
                    self.service.files().create(body=body, media_body=media, fields="id").execute()
                if len(f.relative.parts) == 3:  # campaign/session/file
                    session_folder_id = parent
            return f"https://drive.google.com/drive/folders/{session_folder_id}"
        except HttpError as exc:
            status = getattr(exc.resp, "status", "?")
            raise StorageError(
                f"Google Drive refused the upload (HTTP {status}).",
                "If this keeps happening, run 'scribe drive-login' again. Files are still saved "
                "locally in data/library.",
            ) from exc
        except OSError as exc:
            raise StorageError(
                f"Couldn't reach Google Drive: {exc}",
                "Check your internet connection and click 'Process again'. Files are saved locally.",
            ) from exc
