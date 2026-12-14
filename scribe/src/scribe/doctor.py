"""Setup checks shown by ``scribe doctor`` and on the web UI's Setup page.

Each check returns a plain-English result and, when something is wrong, how to fix
it. Checks never raise: a broken check is reported as a failure instead.
"""

from __future__ import annotations

import importlib.util
import shutil
from dataclasses import dataclass
from typing import Literal

from scribe.campaigns import CampaignStore
from scribe.config import DriveMode, EngineName, Settings

Level = Literal["ok", "warn", "fail"]


@dataclass
class Check:
    name: str
    level: Level
    message: str
    fix: str | None = None


def run_checks(settings: Settings) -> list[Check]:
    checks: list[Check] = []
    for fn in (_anthropic, _engine, _campaigns, _drive, _disk):
        try:
            checks.append(fn(settings))
        except Exception as exc:  # pragma: no cover - defensive
            checks.append(Check(fn.__name__.strip("_"), "fail", f"Check crashed: {exc}"))
    return checks


def _anthropic(settings: Settings) -> Check:
    key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
    if not key.strip():
        return Check(
            "Claude API key",
            "fail",
            "ANTHROPIC_API_KEY is not set, so recaps can't be written.",
            "Create a key at https://console.anthropic.com/settings/keys and add it to .env.",
        )
    return Check("Claude API key", "ok", f"Set. Recaps will use {settings.recap_model}.")


def _engine(settings: Settings) -> Check:
    if settings.transcription_engine == EngineName.WHISPER:
        if importlib.util.find_spec("faster_whisper") is None:
            return Check(
                "Transcription",
                "fail",
                "The Whisper engine is selected but not installed.",
                "Run the setup script again and choose Whisper, or set "
                "TRANSCRIPTION_ENGINE=parakeet in .env.",
            )
        return Check("Transcription", "ok", f"Whisper ({settings.whisper_model}).")
    if importlib.util.find_spec("onnx_asr") is None:
        return Check(
            "Transcription",
            "fail",
            "The Parakeet engine (onnx-asr) is not installed.",
            "Run the setup script again (scripts/setup.ps1 on Windows, scripts/setup.sh otherwise).",
        )
    return Check(
        "Transcription",
        "ok",
        "Parakeet. The model (about 650 MB) downloads automatically the first time.",
    )


def _campaigns(settings: Settings) -> Check:
    campaigns = CampaignStore(settings.campaigns_dir).list()
    if not campaigns:
        return Check(
            "Campaigns",
            "warn",
            "No campaigns yet.",
            "Open the web UI and click 'New campaign', or copy config/campaigns/_example.yaml.",
        )
    unbound = [c.name for c in campaigns if not c.discord.guild_id]
    if unbound:
        return Check(
            "Campaigns",
            "warn",
            f"{len(campaigns)} found, but these have no Discord server set: " + ", ".join(unbound),
            "Add the server ID in the campaign settings so /scribe start can pick it automatically.",
        )
    return Check("Campaigns", "ok", f"{len(campaigns)} found.")


def _drive(settings: Settings) -> Check:
    if settings.drive_mode == DriveMode.OFF:
        return Check(
            "Google Drive",
            "warn",
            "Off. Transcripts and recaps are only saved on this PC.",
            "Set DRIVE_MODE=folder and DRIVE_FOLDER_PATH to your Google Drive folder to sync them.",
        )
    if settings.drive_mode == DriveMode.FOLDER:
        path = settings.drive_folder_path
        if not path or not path.exists():
            return Check(
                "Google Drive",
                "fail",
                f"DRIVE_FOLDER_PATH ({path}) does not exist.",
                "Install Google Drive for Desktop, then set DRIVE_FOLDER_PATH to a folder inside "
                "'My Drive' (for example G:/My Drive on Windows).",
            )
        return Check("Google Drive", "ok", f"Copying into {path}.")
    if not settings.google_client_secret_file.exists():
        return Check(
            "Google Drive",
            "fail",
            "DRIVE_MODE=api but the Google client file is missing.",
            f"Follow docs/google-drive.md and save it as {settings.google_client_secret_file}.",
        )
    return Check("Google Drive", "ok", "Uploading with the Drive API.")


def _disk(settings: Settings) -> Check:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(settings.data_dir).free / 1e9
    # A 4-hour, 6-person session is roughly 0.5-1 GB of Opus audio.
    if free_gb < 2:
        return Check(
            "Disk space",
            "fail",
            f"Only {free_gb:.1f} GB free.",
            "Free up space; a 4-hour session can take about 1 GB.",
        )
    return Check("Disk space", "ok", f"{free_gb:.0f} GB free.")
