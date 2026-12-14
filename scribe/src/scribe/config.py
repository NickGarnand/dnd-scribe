"""Application settings, read from environment variables and the ``.env`` file.

All configuration lives in env vars (12-factor style) so the same code runs on a
DM's PC, in Docker, or on a cloud host later without changes. Secrets such as the
Anthropic key are only ever read from here, never written to disk by Scribe.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from scribe.errors import ConfigError

# The repo root is two levels above src/scribe. Used to find .env and default
# folders when Scribe runs outside Docker.
REPO_ROOT = Path(__file__).resolve().parents[3]


class EngineName(StrEnum):
    PARAKEET = "parakeet"
    WHISPER = "whisper"


class DriveMode(StrEnum):
    OFF = "off"
    # Copy files into a folder that Google Drive for Desktop syncs. Zero setup.
    FOLDER = "folder"
    # Upload with the Drive API (needs a Google OAuth client file). Works in the cloud.
    API = "api"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Folders -------------------------------------------------------------
    data_dir: Path = Field(default=REPO_ROOT / "data")
    campaigns_dir: Path = Field(default=REPO_ROOT / "config" / "campaigns")

    # --- Transcription -------------------------------------------------------
    transcription_engine: EngineName = EngineName.PARAKEET
    # Parakeet model id as understood by onnx-asr.
    parakeet_model: str = "nemo-parakeet-tdt-0.6b-v3"
    # "cpu", "cuda", "directml" or "auto" (try the GPU, fall back to CPU).
    asr_device: str = "auto"
    whisper_model: str = "large-v3-turbo"
    # How many utterances to transcribe between manifest saves. Lower = less
    # repeated work after a crash, higher = less disk churn.
    checkpoint_every: int = 25

    # --- Recap (Claude) ------------------------------------------------------
    anthropic_api_key: SecretStr | None = None
    recap_model: str = "claude-sonnet-5-5"
    # Rough size of one transcript chunk for hierarchical summaries, in characters.
    # ~60k chars is ~15k tokens: big enough for context, small enough to stay focused.
    recap_chunk_chars: int = 60_000

    # --- Google Drive --------------------------------------------------------
    drive_mode: DriveMode = DriveMode.OFF
    drive_folder_path: Path | None = None
    drive_root_folder_name: str = "DND Session Scribe"
    google_client_secret_file: Path = Field(
        default=REPO_ROOT / "config" / "google" / "client_secret.json"
    )
    google_token_file: Path = Field(default=REPO_ROOT / "config" / "google" / "token.json")

    # --- Services ------------------------------------------------------------
    web_host: str = "127.0.0.1"
    web_port: int = 8000
    recorder_url: str = "http://127.0.0.1:8765"
    # Shared secret between the recorder and Scribe. Optional on a single PC,
    # strongly recommended once either service is reachable from a network.
    internal_api_token: SecretStr | None = None
    # Start processing automatically as soon as the recorder says a session ended.
    auto_process: bool = True

    log_level: str = "INFO"

    @field_validator("drive_folder_path", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        # "DRIVE_FOLDER_PATH=" in .env means "not set", not "the current folder".
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("data_dir", "campaigns_dir", mode="after")
    @classmethod
    def _absolute(cls, value: Path) -> Path:
        # Relative paths in .env are relative to the repo root, not to wherever the
        # DM happened to launch the app from.
        return value if value.is_absolute() else (REPO_ROOT / value).resolve()

    # Convenience paths -------------------------------------------------------
    @property
    def sessions_dir(self) -> Path:
        return self.data_dir / "sessions"

    @property
    def memory_dir(self) -> Path:
        return self.data_dir / "memory"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    def require_anthropic_key(self) -> str:
        if not self.anthropic_api_key or not self.anthropic_api_key.get_secret_value().strip():
            raise ConfigError(
                "No Anthropic API key is set, so Claude can't write the recap.",
                "Create a key at https://console.anthropic.com/settings/keys and put it in "
                "your .env file as ANTHROPIC_API_KEY=..., then restart Scribe.",
            )
        return self.anthropic_api_key.get_secret_value().strip()

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.sessions_dir, self.memory_dir, self.campaigns_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process. Tests call ``get_settings.cache_clear()``."""
    try:
        return Settings()
    except Exception as exc:  # pydantic.ValidationError, but keep the message friendly
        raise ConfigError(
            f"One of the settings in your .env file is not valid: {exc}",
            "Compare your .env with .env.example and fix the line mentioned above.",
        ) from exc
